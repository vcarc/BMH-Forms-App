"""
Form Results Import Service - Import form1/form2/form3/form4 results from CSV.

Single responsibility: parse CSV (semicolon, fixed columns), validate rows
(professional exists, patient email, per-form answers), normalize names,
avoid duplicates using existing columns only (no DB alteration), create
Patient/FormResult/UserResponse, build user-friendly log.
"""

import csv
import json
import logging
from app.logging_config import describe_error
from app.services.professionals_import_service import IMPORT_FAILED
import secrets
from datetime import datetime, timedelta
from io import StringIO
from typing import Any, Dict, List, Optional, Tuple

import pytz

from app import db
from app.models import FormResult, Patient, User, UserResponse

logger = logging.getLogger(__name__)

# CSV column layout (0-based): 0-3 meta, 4-35 form1, 36-53 form2, 54-119 form3, 120-140 form4
COL_TIMESTAMP = 0
COL_CHAVE_ACESSO = 1
COL_NOME_COMPLETO = 2
COL_EMAIL_PACIENTE = 3
FORM1_START, FORM1_END = 4, 36   # 32 cols
FORM2_START, FORM2_END = 36, 54  # 18 cols
FORM3_START, FORM3_END = 54, 120  # 66 cols
FORM4_START, FORM4_END = 120, 141  # 21 cols

# Form config: (start_col, end_col, min_val, max_val)
FORM_COLUMNS = {
    'form1': (FORM1_START, FORM1_END, 1, 5),
    'form2': (FORM2_START, FORM2_END, 1, 5),
    'form3': (FORM3_START, FORM3_END, 0, 4),
    'form4': (FORM4_START, FORM4_END, 0, 3),
}

BRAZIL_TZ = pytz.timezone('America/Sao_Paulo')

# Portuguese particles to keep lowercase when not first/last word
NAME_PARTICLES = frozenset({'da', 'de', 'do', 'das', 'dos', 'e'})


def _normalize_name(raw: str) -> str:
    """Title case with particles (da, de, do, etc.) lowercase in the middle."""
    if not raw or not str(raw).strip():
        return ''
    s = ' '.join(str(raw).strip().split())
    words = s.lower().split()
    if not words:
        return ''
    result = []
    for i, w in enumerate(words):
        if w in NAME_PARTICLES and i > 0 and i < len(words) - 1:
            result.append(w)
        else:
            result.append(w.capitalize() if w else w)
    return ' '.join(result)


def _find_patient_by_name(professional_id: int, normalized_name: str) -> Optional[Patient]:
    """Find a patient for this professional with the same normalized name (avoids duplicate when CSV has different email)."""
    if not normalized_name:
        return None
    candidates = Patient.query.filter_by(professional_id=professional_id).all()
    for p in candidates:
        if _normalize_name(p.name) == normalized_name:
            return p
    return None


def _parse_brazil_timestamp(value: str) -> Optional[Any]:
    """Parse DD/MM/YYYY HH:MM:SS or DD/MM/YYYY H:MM:SS as Brazil local, return UTC naive datetime."""
    if not value or not str(value).strip():
        return None
    value = str(value).strip()
    try:
        # Try DD/MM/YYYY HH:MM:SS or DD/MM/YYYY H:MM:SS
        from datetime import datetime
        dt_naive = None
        for fmt in ('%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%d/%m/%Y', '%m/%d/%Y %H:%M:%S', '%m/%d/%Y %H:%M', '%m/%d/%Y'):
            try:
                dt_naive = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
        if dt_naive is None:
            return None
        # Assume parsed as Brazil local
        local_dt = BRAZIL_TZ.localize(dt_naive)
        utc_dt = local_dt.astimezone(pytz.UTC)
        return utc_dt.replace(tzinfo=None)  # naive UTC for DB
    except Exception:
        return None


def _already_imported_same_day(
    professional_id: str,
    user_identifier: str,
    form_name: str,
    created_at: datetime,
    patient_id: Optional[int] = None,
) -> bool:
    """Check if a FormResult already exists for this professional + same person + form on the same day.
    Matches by user_identifier (respondent email) or by patient_id when provided (so same person with
    different email in file is still considered duplicate)."""
    if not created_at:
        return False
    start_of_day = datetime(created_at.year, created_at.month, created_at.day)
    end_of_day = start_of_day + timedelta(days=1)
    base = FormResult.query.filter_by(
        professional_id=professional_id,
        form_name=form_name,
    ).filter(
        FormResult.created_at >= start_of_day,
        FormResult.created_at < end_of_day,
    )
    # Same respondent email → duplicate
    if base.filter_by(user_identifier=user_identifier).first():
        return True
    # Same patient (e.g. matched by name, different email in file) → duplicate
    if patient_id is not None and base.filter_by(patient_id=patient_id).first():
        return True
    return False


def _validate_form_answers(row: List[str], form_name: str) -> Tuple[bool, Dict[str, str]]:
    """Return (all_valid, form_data dict). If any cell empty/invalid, all_valid=False and form_data may be partial."""
    start, end, min_v, max_v = FORM_COLUMNS[form_name]
    form_data = {}
    all_valid = True
    for i in range(start, end):
        q_id = i - start + 1
        if i >= len(row):
            all_valid = False
            continue
        cell = row[i]
        if cell is None or (isinstance(cell, str) and not cell.strip()):
            all_valid = False
            continue
        try:
            v = int(str(cell).strip())
            if min_v <= v <= max_v:
                form_data[str(q_id)] = str(v)
            else:
                all_valid = False
        except (ValueError, TypeError):
            all_valid = False
    return all_valid, form_data


def _get_form_answers(row: List[str], form_name: str) -> Dict[str, str]:
    """Extract form answers as {question_id: value} for valid cells only (no validation)."""
    start, end, _min, _max = FORM_COLUMNS[form_name]
    form_data = {}
    for i in range(start, min(end, len(row))):
        q_id = i - start + 1
        cell = row[i]
        if cell is None:
            continue
        s = str(cell).strip()
        if s == '':
            continue
        try:
            v = int(s)
            form_data[str(q_id)] = str(v)
        except (ValueError, TypeError):
            pass
    return form_data


def run_import(
    file_path_or_stream,
    dry_run: bool = True,
    batch_size: int = 50,
    run_by_user_id: Optional[int] = None,
    file_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Parse CSV and optionally import form results.

    Args:
        file_path_or_stream: path (str) or file-like object (e.g. open file)
        dry_run: if True, only validate and return report; no DB writes
        batch_size: commit every N rows when not dry_run
        run_by_user_id: user id who ran the import (for history)
        file_name: original filename (for history)

    Returns:
        {
            "rows_processed": int,
            "rows_skipped": int,
            "forms_imported": int,
            "log_lines": [str],
            "errors": [str],
        }
    """
    log_lines: List[str] = []
    errors: List[str] = []
    rows_processed = 0
    rows_skipped = 0
    forms_imported = 0

    def log(msg: str):
        log_lines.append(msg)

    try:
        if hasattr(file_path_or_stream, 'read'):
            content = file_path_or_stream.read()
            if isinstance(content, bytes):
                content = content.decode('utf-8-sig', errors='replace')
            reader = csv.reader(StringIO(content), delimiter=';')
        else:
            with open(file_path_or_stream, 'r', encoding='utf-8-sig', newline='') as f:
                reader = csv.reader(f, delimiter=';')

        rows = list(reader)
        if not rows:
            log("N Arquivo vazio ou sem linhas.")
            return {
                "rows_processed": 0,
                "rows_skipped": 0,
                "forms_imported": 0,
                "log_lines": log_lines,
                "errors": errors,
            }

        header = rows[0]
        data_rows = rows[1:]
        # Pad rows to 141 columns to avoid IndexError (Excel/CSV may have trailing empty cells omitted)
        REQUIRED_COLS = 141
        data_rows = [
            (row + [''] * (REQUIRED_COLS - len(row))) if len(row) < REQUIRED_COLS else row[:REQUIRED_COLS]
            for row in data_rows
        ]
        line_num = 2  # 1-based, first data row

        for row in data_rows:
            if len(row) < 4:
                log(f"R Linha {line_num}: Formato inválido (colunas insuficientes).")
                rows_skipped += 1
                line_num += 1
                continue

            # Empty row
            if not any(cell and str(cell).strip() for cell in row[:4]):
                line_num += 1
                continue

            chave = str(row[COL_CHAVE_ACESSO]).strip().lower() if len(row) > COL_CHAVE_ACESSO else ''
            if not chave:
                log(f"R Linha {line_num}: Chave de acesso em branco.")
                rows_skipped += 1
                line_num += 1
                continue

            professional = User.query.filter_by(email=chave).first()
            if not professional:
                log(f"R Linha {line_num}: Profissional não encontrado ({chave}).")
                rows_skipped += 1
                line_num += 1
                continue

            professional_id = str(professional.id)
            patient_email = str(row[COL_EMAIL_PACIENTE]).strip().lower() if len(row) > COL_EMAIL_PACIENTE else ''
            if not patient_email or '@' not in patient_email:
                log(f"R Linha {line_num}: E-mail do respondente inválido ou vazio.")
                rows_skipped += 1
                line_num += 1
                continue

            # Self-evaluation: when respondent email equals professional email (chave). No patient record; name already set.
            is_self_evaluation = patient_email == chave

            ts_value = row[COL_TIMESTAMP] if len(row) > COL_TIMESTAMP else ''
            created_at = _parse_brazil_timestamp(ts_value)
            if not created_at:
                log(f"R Linha {line_num}: Data/hora inválida.")
                rows_skipped += 1
                line_num += 1
                continue

            # Per-form validation
            forms_to_import = []
            for form_name in ('form1', 'form2', 'form3', 'form4'):
                valid, form_data = _validate_form_answers(row, form_name)
                if valid and form_data:
                    forms_to_import.append((form_name, form_data))
                elif not valid and form_data:
                    log(f"R Linha {line_num}: Formulário {form_name[-1]} ignorado (respostas vazias ou inválidas).")

            if not forms_to_import:
                log(f"R Linha {line_num}: Nenhum formulário com dados válidos.")
                rows_skipped += 1
                line_num += 1
                continue

            patient = None
            if not is_self_evaluation:
                # 1) Match by email (same professional + same email) → use existing patient
                patient = Patient.query.filter_by(email=patient_email, professional_id=professional.id).first()
                if not patient:
                    raw_name = row[COL_NOME_COMPLETO] if len(row) > COL_NOME_COMPLETO else ''
                    name = _normalize_name(raw_name)
                    if not name:
                        log(f"R Linha {line_num}: Nome em branco (paciente novo).")
                        rows_skipped += 1
                        line_num += 1
                        continue
                    # 2) Match by name (same professional + same normalized name) → use existing, do not create duplicate
                    patient = _find_patient_by_name(professional.id, name)
                    if patient:
                        log(f"G Linha {line_num}: Paciente já cadastrado com outro e-mail — usando registro existente '{patient.name}' (e-mail cadastrado: {patient.email}; e-mail no arquivo: {patient_email}).")
                    elif not dry_run:
                        # 3) No match by email or name → create new patient
                        patient = Patient(name=name, email=patient_email, professional_id=professional.id)
                        db.session.add(patient)
                        db.session.flush()
                        log(f"G Linha {line_num}: Paciente {patient_email} não estava registrado — criado como '{name}'.")
            # user_identifier and patient_id for FormResult: self-eval uses professional email and patient_id=NULL
            user_identifier = chave if is_self_evaluation else patient_email
            patient_id_value = None if is_self_evaluation else (patient.id if patient else None)

            if dry_run:
                # During validation, show which forms would be skipped as already imported (same person/professional/form/day)
                would_import = []
                would_skip = []
                for form_name, _ in forms_to_import:
                    if _already_imported_same_day(professional_id, user_identifier, form_name, created_at, patient_id_value):
                        would_skip.append(form_name[-1])
                    else:
                        would_import.append(form_name[-1])
                if would_skip and not would_import:
                    log(f"R Linha {line_num}: Formulários {', '.join(sorted(would_skip))} já importados para esta data — seriam ignorados na confirmação.")
                elif would_skip:
                    form_list_str = ", ".join(sorted(would_import))
                    label = f"formulário {form_list_str}" if len(would_import) == 1 else f"formulários {form_list_str}"
                    log(f"R Linha {line_num}: Formulários {', '.join(sorted(would_skip))} já importados para esta data — seriam ignorados. Importando {label}.")
                if would_import:
                    form_list = ", ".join(sorted(would_import))
                    label = f"formulário {form_list}" if len(would_import) == 1 else f"formulários {form_list}"
                    if is_self_evaluation:
                        log(f"G Linha {line_num}: importando {label} de {chave} (autoavaliação) - profissional {chave}")
                    else:
                        log(f"G Linha {line_num}: importando {label} de {patient_email} - profissional {chave}")
                rows_processed += 1
                forms_imported += len(would_import)
                line_num += 1
                continue

            # Create FormResult + UserResponse for each form (skip if already exists same professional/patient/form/day)
            count_imported_this_row = 0
            for form_name, form_data in forms_to_import:
                if _already_imported_same_day(professional_id, user_identifier, form_name, created_at, patient_id_value):
                    log(f"R Linha {line_num}: Formulário {form_name[-1]} já importado para esta data — ignorado.")
                    continue
                try:
                    scoring_module = __import__(
                        f'app.blueprints.forms.{form_name}.scoring',
                        fromlist=['process_responses']
                    )
                    result_data = scoring_module.process_responses(form_data)
                except Exception as e:
                    logger.error("Scoring failed for %s: %s", form_name, describe_error(e))
                    log(f"R Linha {line_num}: não foi possível calcular o formulário {form_name[-1]}.")
                    continue

                form_token = secrets.token_urlsafe(16)
                fr = FormResult(
                    form_name=form_name,
                    user_identifier=user_identifier,
                    professional_id=professional_id,
                    patient_id=patient_id_value,
                    submission_status='completed',
                    result_data=json.dumps(result_data),
                    created_at=created_at,
                    form_token=form_token,
                )
                db.session.add(fr)
                db.session.flush()

                for q_id, answer in form_data.items():
                    ur = UserResponse(
                        user_identifier=user_identifier,
                        form_name=form_name,
                        question_id=int(q_id),
                        answer=str(answer),
                        professional_id=professional_id,
                        form_token=form_token,
                    )
                    db.session.add(ur)
                forms_imported += 1
                count_imported_this_row += 1
                form_label = {"form1": "1", "form2": "2", "form3": "3", "form4": "4"}.get(form_name, form_name)
                log(f"G Linha {line_num}: Formulário {form_label} importado para {user_identifier}.")

            if count_imported_this_row > 0:
                suffix = " (autoavaliação)" if is_self_evaluation else ""
                log(f"G Linha {line_num}: Total de {count_imported_this_row} formulário(s) importado(s) para {user_identifier}{suffix}.")

            rows_processed += 1
            if rows_processed % batch_size == 0:
                db.session.commit()

            line_num += 1
        # end for row

        if not dry_run and (rows_processed > 0 or forms_imported > 0):
            db.session.commit()

    except Exception as e:
        logger.error("Form results import failed: %s", describe_error(e))
        errors.append(IMPORT_FAILED)
        log(f"R {IMPORT_FAILED}")  # So user sees it in validation report
        if not dry_run:
            db.session.rollback()

    # Summary: use "a importar" when dry run (simulation), "importados" when real run (no dot)
    if dry_run:
        log(f"N Resumo: {rows_processed} linhas processadas, {forms_imported} formulários prontos para importação, {rows_skipped} linhas ignoradas (não aptas).")
        log("N Na confirmação, duplicados (mesmo profissional/paciente/formulário/data) serão ignorados.")
    else:
        log(f"N Resumo: {rows_processed} linhas processadas, {forms_imported} formulários importados, {rows_skipped} linhas não aptas.")

    result = {
        "rows_processed": rows_processed,
        "rows_skipped": rows_skipped,
        "forms_imported": forms_imported,
        "log_lines": log_lines,
        "errors": errors,
    }

    return result


def to_validation_session(result: Dict[str, Any]) -> Dict[str, Any]:
    """Map canonical run_import result to session['results_import_validation'] (after validar)."""
    return {
        'rows_processed': int(result.get('rows_processed', 0)),
        'rows_skipped': int(result.get('rows_skipped', 0)),
        'forms_imported': int(result.get('forms_imported', 0)),
        'log_lines': result.get('log_lines', []),
        'errors': result.get('errors', []),
    }


def to_last_import_session(result: Dict[str, Any], timestamp: str) -> Dict[str, Any]:
    """Map canonical run_import result to session['last_results_import_run'] (after confirmar)."""
    return {
        'timestamp': timestamp,
        'rows_processed': result.get('rows_processed', 0),
        'rows_skipped': result.get('rows_skipped', 0),
        'forms_imported': result.get('forms_imported', 0),
        'log_lines': result.get('log_lines', []),
        'errors': result.get('errors', []),
    }
