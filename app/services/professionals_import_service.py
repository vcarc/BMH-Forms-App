# app/services/professionals_import_service.py
"""
Import professionals from CSV/Excel: ID DAV, CPF, Nome do Profissional.
Logic is driven by CPF first.

- CPF exists in system + id_dav full → CVS member (set/update id_dav, is_cvs_member=True).
- CPF exists in system + id_dav empty → not CVS member (id_dav=None, is_cvs_member=False).
- CPF does not exist → always register. If id_dav full → CVS member; if empty → not CVS member.

Blank row or duplicate CPF in file → skip.
"""
import logging
from app.logging_config import describe_error
import re
from dataclasses import dataclass
from io import StringIO
from typing import Dict, Any, List, Optional, Union, Tuple
import pandas as pd
from app import db
from app.models import User, CVSMember

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = ['ID DAV', 'CPF', 'Nome do Profissional']
FIRST_DATA_LINE = 2

# Log prefix: G=green, R=red, N=neutral
LOG_GREEN = 'G'
LOG_RED = 'R'
LOG_NEUTRAL = 'N'


@dataclass(frozen=True)
class RowOutcome:
    """Result of processing one row: what to log and how to update counters."""
    message: str
    log_kind: str  # LOG_GREEN, LOG_RED, LOG_NEUTRAL
    rows_processed_delta: int = 0
    rows_skipped_delta: int = 0
    added_delta: int = 0
    skipped_delta: int = 0  # "atualizados"

    def apply_to(self, counters: Dict[str, int]) -> None:
        """Update counters in place."""
        counters['rows_processed'] += self.rows_processed_delta
        counters['rows_skipped'] += self.rows_skipped_delta
        counters['added'] += self.added_delta
        counters['skipped'] += self.skipped_delta


@dataclass(frozen=True)
class ParsedRow:
    """One row parsed from the file (valid CPF + name)."""
    line_num: int
    id_dav: Optional[str]
    cpf_normalized: str
    cpf_formatted: str
    cpf_display: str
    full_name: str


# --- Pure helpers (no DB, no I/O) ---

def _normalize_cpf(raw: str) -> str:
    """Digits only; empty if nothing left."""
    if not raw or not str(raw).strip():
        return ''
    return re.sub(r'\D', '', str(raw).strip())


def _format_cpf(digits: str) -> str:
    """Format 11 digits as xxx.xxx.xxx-xx."""
    if not digits or len(digits) != 11:
        return digits
    return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"


def _plural(count: int, one: str, many: str) -> str:
    """Return one or many based on count."""
    return one if count == 1 else many.format(n=count).replace('{n}', str(count))


def _plural_pt(count: int, one: str, many_template: str) -> str:
    """Portuguese: one='1 linha processada', many_template='{n} linhas processadas'."""
    if count == 1:
        return one
    return many_template.format(n=count)


# --- File / dataframe ---

def _read_dataframe(source: Union[str, Any]) -> pd.DataFrame:
    """Load CSV or Excel from path or file-like. Caller handles exceptions."""
    if hasattr(source, 'read'):
        content = source.read()
        if isinstance(content, bytes):
            content = content.decode('utf-8-sig', errors='replace')
        return pd.read_csv(StringIO(content), sep=';', encoding='utf-8-sig')
    path_lower = source.lower()
    if path_lower.endswith('.xlsx') or path_lower.endswith('.xls'):
        return pd.read_excel(source)
    return pd.read_csv(source, sep=';', encoding='utf-8-sig')


def _compute_duplicate_cpfs(df: pd.DataFrame) -> set:
    """CPFs that appear more than once (all rows with these are ignored)."""
    counts: Dict[str, int] = {}
    for _, row in df.iterrows():
        cpf_n = _normalize_cpf(str(row.get('CPF', '')).strip() if pd.notna(row.get('CPF')) else '')
        if cpf_n and len(cpf_n) == 11:
            counts[cpf_n] = counts.get(cpf_n, 0) + 1
    return {c for c, n in counts.items() if n > 1}


def _parse_row(row: Any, line_num: int) -> Optional[ParsedRow]:
    """Extract and validate row fields. Returns None if blank (no CPF or no name)."""
    id_dav_val = str(row.get('ID DAV', '')).strip() if pd.notna(row.get('ID DAV')) else ''
    id_dav = id_dav_val or None
    cpf_normalized = _normalize_cpf(str(row.get('CPF', '')).strip() if pd.notna(row.get('CPF')) else '')
    full_name = str(row.get('Nome do Profissional', '')).strip() if pd.notna(row.get('Nome do Profissional')) else ''
    if not cpf_normalized or not full_name:
        return None
    cpf_formatted = _format_cpf(cpf_normalized)
    cpf_display = cpf_formatted if len(cpf_normalized) == 11 else (cpf_normalized or '(vazio)')
    return ParsedRow(
        line_num=line_num,
        id_dav=id_dav,
        cpf_normalized=cpf_normalized,
        cpf_formatted=cpf_formatted,
        cpf_display=cpf_display,
        full_name=full_name,
    )


def _lookup_professional(cpf_normalized: str, cpf_formatted: str) -> Tuple[Optional[User], Optional[CVSMember]]:
    """Find User and CVSMember by CPF (normalized or formatted). Single-row lookup."""
    user = User.query.filter(
        (User.cpf == cpf_normalized) | (User.cpf == cpf_formatted)
    ).first()
    member = CVSMember.query.filter(
        (CVSMember.cpf == cpf_normalized) | (CVSMember.cpf == cpf_formatted)
    ).first()
    return user, member


def _load_professionals_by_cpf(
    df: pd.DataFrame,
    duplicate_cpfs: set,
) -> Tuple[Dict[str, User], Dict[str, CVSMember]]:
    """
    One-time load: collect all CPF strings from rows that will be processed (not blank, not duplicate),
    then query Users and CVSMembers in two batch queries. Return dicts keyed by normalized CPF.
    """
    all_cpf_strings: set = set()
    line_num = FIRST_DATA_LINE
    for _, row in df.iterrows():
        parsed = _parse_row(row, line_num)
        if parsed and parsed.cpf_normalized not in duplicate_cpfs:
            all_cpf_strings.add(parsed.cpf_normalized)
            all_cpf_strings.add(parsed.cpf_formatted)
        line_num += 1
    if not all_cpf_strings:
        return {}, {}
    cpf_list = list(all_cpf_strings)
    # Chunk if huge to avoid SQL IN limit (e.g. MySQL 1000)
    chunk_size = 500
    users: List[User] = []
    members: List[CVSMember] = []
    for i in range(0, len(cpf_list), chunk_size):
        chunk = cpf_list[i : i + chunk_size]
        users.extend(User.query.filter(User.cpf.in_(chunk)).all())
        members.extend(CVSMember.query.filter(CVSMember.cpf.in_(chunk)).all())
    user_by_cpf: Dict[str, User] = {}
    for u in users:
        n = _normalize_cpf(u.cpf or '')
        if n:
            user_by_cpf[n] = u
    member_by_cpf: Dict[str, CVSMember] = {}
    for m in members:
        n = _normalize_cpf(m.cpf or '')
        if n:
            member_by_cpf[n] = m
    return user_by_cpf, member_by_cpf


# --- Row handlers: one branch each, return RowOutcome, perform DB changes when not dry_run ---

def _handle_blank_row(line_num: int) -> RowOutcome:
    return RowOutcome(
        message=f"Linha {line_num}: CPF ou Nome em branco.",
        log_kind=LOG_RED,
        rows_skipped_delta=1,
    )


def _handle_duplicate_cpf_in_file(parsed: ParsedRow) -> RowOutcome:
    return RowOutcome(
        message=f"Linha {parsed.line_num}: CPF duplicado no arquivo ({parsed.cpf_display}), linha ignorada.",
        log_kind=LOG_RED,
        rows_skipped_delta=1,
    )


def _handle_row_without_id_dav(
    parsed: ParsedRow,
    user: Optional[User],
    member: Optional[CVSMember],
    dry_run: bool,
) -> RowOutcome:
    """
    No ID DAV in row. CPF exists: set not CVS member (id_dav=None, is_cvs_member=False).
    CPF doesn't exist: always register new professional, not CVS member (id_dav=None).
    """
    # CPF exists in system: update to not CVS member
    if member or user:
        had_cvs = (member and member.id_dav) or (user and user.is_cvs_member)
        if not dry_run:
            if member and member.id_dav:
                member.id_dav = None
            if user:
                user.is_cvs_member = False
        msg = (
            f"Linha {parsed.line_num}: removendo status como membro CVS do profissional {parsed.full_name} ({parsed.cpf_display})."
            if had_cvs
            else f"Linha {parsed.line_num}: profissional já cadastrado sem status de membro CVS ({parsed.cpf_display}), linha ignorada."
        )
        return RowOutcome(
            message=msg,
            log_kind=LOG_GREEN if had_cvs else LOG_RED,
            rows_processed_delta=1 if had_cvs else 0,
            rows_skipped_delta=0 if had_cvs else 1,
        )
    # CPF doesn't exist: always register (professional, not CVS member)
    if not dry_run:
        db.session.add(CVSMember(full_name=parsed.full_name, cpf=parsed.cpf_normalized, id_dav=None))
    return RowOutcome(
        message=f"Linha {parsed.line_num}: importando profissional {parsed.full_name} ({parsed.cpf_display}).",
        log_kind=LOG_GREEN,
        rows_processed_delta=1,
    )


def _handle_row_with_id_dav(
    parsed: ParsedRow,
    id_dav: str,
    user: Optional[User],
    member: Optional[CVSMember],
    dry_run: bool,
) -> RowOutcome:
    """
    ID DAV in row: skip if already member with id_dav; else set id_dav on existing or create new.
    Sets user.is_cvs_member = True when we add/update the link.
    """
    if member:
        if member.id_dav:
            return RowOutcome(
                message=f"Linha {parsed.line_num}: profissional já cadastrado como membro CVS ({parsed.cpf_display}), linha ignorada.",
                log_kind=LOG_RED,
                rows_skipped_delta=1,
            )
        if not dry_run:
            member.cpf = parsed.cpf_normalized
            member.id_dav = id_dav
        if user and not dry_run:
            user.is_cvs_member = True
        return RowOutcome(
            message=f"Linha {parsed.line_num}: atualizando profissional {parsed.full_name} ({parsed.cpf_display}), adicionando status como membro CVS.",
            log_kind=LOG_GREEN,
            rows_processed_delta=1,
            skipped_delta=1,
        )
    if not dry_run:
        db.session.add(CVSMember(full_name=parsed.full_name, cpf=parsed.cpf_normalized, id_dav=id_dav))
        if user:
            user.is_cvs_member = True
    return RowOutcome(
        message=f"Linha {parsed.line_num}: importando profissional {parsed.full_name} ({parsed.cpf_display}), adicionando status como membro CVS.",
        log_kind=LOG_GREEN,
        rows_processed_delta=1,
        added_delta=1,
    )


# --- Summary formatting ---

def _append_summary(
    log_lines: List[str],
    rows_processed: int,
    rows_skipped: int,
    added: int,
    skipped: int,
    dry_run: bool,
) -> None:
    """Append the Resumo line to log_lines."""
    lp = _plural_pt(rows_processed, '1 linha processada', '{n} linhas processadas')
    li = _plural_pt(rows_skipped, '1 linha ignorada', '{n} linhas ignoradas')
    if dry_run:
        ready = added + skipped
        prof = _plural_pt(ready, '1 profissional pronto para importação', '{n} profissionais prontos para importação')
        log_lines.append(f"{LOG_NEUTRAL} Resumo: {lp}, {prof}, {li}.")
    else:
        add_str = _plural_pt(added, '1 profissional adicionado', '{n} profissionais adicionados')
        upd_str = _plural_pt(skipped, '1 atualizado', '{n} atualizados')
        log_lines.append(f"{LOG_NEUTRAL} Resumo: {lp}, {add_str}, {upd_str}, {li}.")


# --- Main entry ---

IMPORT_FAILED = 'Não foi possível concluir a importação. Tente novamente.'

def run_import(
    file_path_or_stream: Union[str, Any],
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Parse CSV/Excel and import professionals. Returns canonical result dict.
    """
    log_lines: List[str] = []
    skipped_records: List[str] = []
    counters = {'rows_processed': 0, 'rows_skipped': 0, 'added': 0, 'skipped': 0}

    def log(msg: str, kind: str = LOG_NEUTRAL):
        log_lines.append(f"{kind} {msg}")

    try:
        df = _read_dataframe(file_path_or_stream)
    except Exception as e:
        logger.error("Professionals import: failed to read file: %s", describe_error(e))
        log(IMPORT_FAILED, LOG_RED)
        return _canonical_result(log_lines, counters, skipped_records, IMPORT_FAILED)

    try:
        if not all(col in df.columns for col in REQUIRED_COLUMNS):
            err = f"O arquivo deve conter as colunas: {', '.join(REQUIRED_COLUMNS)}"
            log(err, LOG_RED)
            return _canonical_result(log_lines, counters, skipped_records, err)

        duplicate_cpfs = _compute_duplicate_cpfs(df)
        user_by_cpf, member_by_cpf = _load_professionals_by_cpf(df, duplicate_cpfs)
        line_num = FIRST_DATA_LINE

        for _, row in df.iterrows():
            try:
                parsed = _parse_row(row, line_num)
                if parsed is None:
                    outcome = _handle_blank_row(line_num)
                    skipped_records.append(f"Linha {line_num}: CPF ou Nome em branco.")
                elif parsed.cpf_normalized in duplicate_cpfs:
                    outcome = _handle_duplicate_cpf_in_file(parsed)
                    skipped_records.append(f"Linha {line_num}: CPF duplicado no arquivo.")
                else:
                    user = user_by_cpf.get(parsed.cpf_normalized)
                    member = member_by_cpf.get(parsed.cpf_normalized)
                    if not parsed.id_dav:
                        outcome = _handle_row_without_id_dav(parsed, user, member, dry_run)
                    else:
                        outcome = _handle_row_with_id_dav(parsed, parsed.id_dav, user, member, dry_run)

                log(outcome.message, outcome.log_kind)
                outcome.apply_to(counters)
            except Exception as e:
                name = parsed.full_name if parsed else '?'
                disp = parsed.cpf_display if parsed else '(vazio)'
                logger.error("Professionals import: line %s failed: %s", line_num, describe_error(e))
                log(f"Linha {line_num}: {name} ({disp}) — não foi possível importar este registro.", LOG_RED)
                counters['rows_skipped'] += 1
                skipped_records.append(f"Linha {line_num}: não foi possível importar este registro.")
            line_num += 1

        if not dry_run:
            db.session.commit()

        _append_summary(
            log_lines,
            counters['rows_processed'],
            counters['rows_skipped'],
            counters['added'],
            counters['skipped'],
            dry_run,
        )
        return _canonical_result(
            log_lines, counters, skipped_records, None,
            users_ready=counters['added'] + counters['skipped'],
        )
    except Exception as e:
        logger.error("Professionals import: run failed: %s", describe_error(e))
        if not dry_run:
            db.session.rollback()
        log(IMPORT_FAILED, LOG_RED)
        return _canonical_result(log_lines, counters, skipped_records, IMPORT_FAILED)


def _canonical_result(
    log_lines: List[str],
    counters: Dict[str, int],
    skipped_records: List[str],
    error: Optional[str],
    users_ready: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the result dict expected by routes and session mappers."""
    return {
        'log_lines': log_lines,
        'rows_processed': counters['rows_processed'],
        'rows_skipped': counters['rows_skipped'],
        'users_ready': users_ready if users_ready is not None else (counters['added'] + counters['skipped']),
        'errors': [error] if error else [],
        'added': counters['added'],
        'skipped': counters['skipped'],
        'total': counters['rows_processed'],
        'skipped_records': skipped_records,
        'error': error,
    }


def to_validation_session(result: Dict[str, Any]) -> Dict[str, Any]:
    """Map canonical result to session['professionals_import_validation']."""
    return {
        'rows_processed': int(result.get('rows_processed', 0)),
        'rows_skipped': int(result.get('rows_skipped', 0)),
        'professionals_ready': int(result.get('users_ready', 0)),
        'log_lines': result.get('log_lines', []),
        'errors': result.get('errors', []),
    }


def to_import_results_session(result: Dict[str, Any], timestamp: str) -> Dict[str, Any]:
    """Map canonical result to session['import_results'] (after confirm)."""
    return {
        'summary': {
            'added': result.get('added', 0),
            'skipped': result.get('skipped', 0),
            'total': result.get('total', 0),
        },
        'skipped_records': result.get('skipped_records', []),
        'timestamp': timestamp,
        'log_lines': result.get('log_lines', []),
    }
