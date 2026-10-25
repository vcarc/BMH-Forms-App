"""
Comparison Service - Business logic for comparing form results.

This module contains the core business logic for comparing multiple form results
of the same type and computing an overall trend label for the comparison view.

Single Responsibility: Handle form result comparison logic and trend label (overall_trend).

Key Design Decisions:
- Generic service that works for all form types (form1, form2, form3, form4)
- Reuses existing scoring functions from form modules
- Computes a single overall trend (improving / declining / stable) from total score, oldest vs newest
- Only compares completed forms
- Maximum 4 forms can be compared at once
"""

# ============================================================================
# IMPORTS
# ============================================================================

# Standard library imports
import importlib
from collections import defaultdict
from typing import List, Dict, Optional
import logging

# Local application imports
from app.extensions import db
from app.models import FormResult
from app.services.time_service import TimeService
from app.services.result_template_service import ResultTemplateService
from app.services.form_status_service import FormStatusService

# ============================================================================
# LOGGING SETUP
# ============================================================================

logger = logging.getLogger(__name__)

# ============================================================================
# COMPARISON SERVICE CLASS
# ============================================================================

class ComparisonService:
    """
    Service for comparing form results of the same type.
    
    This service handles:
    - Fetching comparable forms (completed forms of same type)
    - Preparing comparison data for multiple form results
    - Computing overall trend label (Evolução Positiva / Atenção Necessária / Estável)
    - Formatting data for template rendering
    
    Supports all form types: form1, form2, form3, form4
    """
    
    MAX_COMPARISON_FORMS = 4
    VALID_FORM_NAMES = ('form1', 'form2', 'form3', 'form4')

    # Config for overall trend label: Pontuação Total only (oldest vs newest)
    _INSIGHT_CONFIG = {
        'form1': {
            'total_key': 'readiness_score',
            'higher_is_better': True,
            'stable_threshold': 0.5,
            'change_threshold': 0.5,
        },
        'form2': {
            'total_key': 'total_score',
            'higher_is_better': True,
            'stable_threshold': 2,
            'change_threshold': 2,
        },
        'form3': {
            'total_key': 'total_score',
            'higher_is_better': False,
            'stable_threshold': 4,
            'change_threshold': 4,
        },
        # form4 uses _calculate_form4_insights (subscales), not total-only
    }

    def __init__(self):
        """Initialize comparison service with required dependencies."""
        self.time_service = TimeService()
        self.result_template_service = ResultTemplateService()
        self.form_status_service = FormStatusService()
    
    # ========================================================================
    # SECTION 1: PUBLIC API - MAIN COMPARISON METHODS
    # ========================================================================
    
    def get_comparable_forms(
        self, 
        user_id: int, 
        form_name: str, 
        is_self_evaluation: bool = True,
        patient_id: Optional[int] = None
    ) -> List[Dict]:
        """
        Get list of completed forms of the same type that can be compared.
        
        Args:
            user_id: The professional's database ID
            form_name: Form type to find (form1, form2, form3, form4)
            is_self_evaluation: Whether to get self-evaluation forms (True) 
                              or patient forms (False)
            patient_id: Resolved patient database ID, or None for self-evaluation (required if is_self_evaluation=False)
        
        Returns:
            List of dictionaries with form result information:
            [
                {
                    'id': int,
                    'short_id': str,
                    'form_name': str,
                    'created_at': datetime,
                    'display_date': str,
                    'score_summary': str,  # Quick score preview
                    'form_display_name': str
                },
                ...
            ]
            Sorted by created_at (newest first)
            
        Note:
            - Self-evaluations: Only queries forms where patient_id IS NULL
            - Patient forms: Queries forms for specific patient_id
        """
        try:
            # Query forms based on evaluation type
            if is_self_evaluation:
                # CASE 1: Self-evaluations (patient_id IS NULL only)
                # Self-evaluations are strictly forms where patient_id IS NULL
                # Each professional can have only one of each form type in self-evaluation
                # NOTE: Self-evaluations should NOT have compare button (only 1 of each form type)
                logger.debug(f"CASE 1 (Self-evaluation): Querying forms with patient_id NULL: user_id={user_id}, form_name={form_name}")
                results = self.form_status_service.query_self_evaluation_forms(
                    professional_id=user_id,
                    form_names=[form_name],
                    statuses=['completed'],
                    order_by_created_desc=True
                )
                logger.debug(f"CASE 1: Found {len(results)} self-evaluation forms (patient_id NULL)")
                for r in results:
                    logger.debug(f"  - Form {r.id}: patient_id={r.patient_id}, status={r.submission_status}, created={r.created_at}")
            else:
                # CASE 2: Patient forms comparison (patient_id must be resolved database ID; callers use _resolve_patient_id)
                if patient_id is None:
                    logger.warning(f"CASE 2 (Patient forms): patient_id is required for patient form comparison")
                    results = []
                else:
                    logger.debug(f"CASE 2 (Patient forms): Querying forms for patient_id={patient_id}, form_name={form_name}")
                    results = FormResult.query.filter(
                        FormResult.professional_id == str(user_id),
                        FormResult.patient_id == patient_id,
                        FormResult.form_name == form_name,
                        FormResult.submission_status == 'completed'
                    ).order_by(FormResult.created_at.desc()).all()
                    logger.debug(f"CASE 2: Found {len(results)} patient forms for patient_id={patient_id}")
                    for r in results:
                        logger.debug(f"  - Form {r.id}: patient_id={r.patient_id}, status={r.submission_status}, created={r.created_at}")
            
            if not results:
                logger.warning(f"No completed {form_name} forms found for user {user_id}")
                return []
            return self._build_comparable_forms_list(results, form_name)

        except Exception as e:
            logger.error(f"Error getting comparable forms for user {user_id}, form {form_name}: {str(e)}", exc_info=True)
            return []

    def get_all_comparable_forms(
        self,
        user_id: int,
        is_self_evaluation: bool = True,
        patient_id: Optional[int] = None,
    ) -> Dict[str, List[Dict]]:
        """
        Get comparable forms for all form types in one batched query.
        Returns dict: { 'form1': [...], 'form2': [...], 'form3': [...], 'form4': [...] }.
        """
        try:
            if is_self_evaluation:
                results = self.form_status_service.query_self_evaluation_forms(
                    professional_id=user_id,
                    form_names=list(self.VALID_FORM_NAMES),
                    statuses=['completed'],
                    order_by_created_desc=True,
                )
            else:
                if patient_id is None:
                    return {form_type: [] for form_type in self.VALID_FORM_NAMES}
                results = FormResult.query.filter(
                    FormResult.professional_id == str(user_id),
                    FormResult.patient_id == patient_id,
                    FormResult.form_name.in_(self.VALID_FORM_NAMES),
                    FormResult.submission_status == 'completed',
                ).order_by(FormResult.created_at.desc()).all()

            by_form = defaultdict(list)
            for r in results:
                by_form[r.form_name].append(r)
            for form_type in by_form:
                by_form[form_type].sort(key=lambda x: x.created_at, reverse=True)

            return {
                form_type: self._build_comparable_forms_list(
                    by_form.get(form_type, []),
                    form_type,
                )
                for form_type in self.VALID_FORM_NAMES
            }
        except Exception as e:
            logger.error(f"Error in get_all_comparable_forms: {str(e)}", exc_info=True)
            return {form_type: [] for form_type in self.VALID_FORM_NAMES}

    def _fallback_comparable_entry(
        self, result: FormResult, form_name: str, use_display_name: bool = True
    ) -> Dict:
        """Build a comparable-form dict with fallback/N/A values (used on error or missing result)."""
        display_date = str(result.created_at.date()) if result.created_at else 'N/A'
        form_display_name = (
            self.result_template_service.get_form_display_name(form_name)
            if use_display_name else form_name
        )
        return {
            'id': result.id,
            'short_id': result.short_id or f"form_{result.id}",
            'form_name': result.form_name or form_name,
            'created_at': result.created_at,
            'display_date': display_date,
            'score_summary': 'N/A',
            'form_display_name': form_display_name,
        }

    def _build_comparable_forms_list(
        self, results: List[FormResult], form_name: str
    ) -> List[Dict]:
        """Build list of comparable-form dicts from FormResult list (shared by get_comparable_forms and get_all_comparable_forms)."""
        comparable_forms = []
        for result in results:
            try:
                try:
                    score_summary = self._get_score_summary(result, form_name)
                except Exception as score_error:
                    logger.warning(f"Could not get score summary for form {result.id}: {str(score_error)}")
                    score_summary = 'N/A'
                try:
                    display_date = self.time_service.format_datetime(result.created_at, 'date')
                except Exception as date_error:
                    logger.warning(f"Could not format date for form {result.id}: {str(date_error)}")
                    display_date = str(result.created_at.date()) if result.created_at else 'N/A'
                try:
                    form_display_name = self.result_template_service.get_form_display_name(form_name)
                except Exception as name_error:
                    logger.warning(f"Could not get display name for {form_name}: {str(name_error)}")
                    form_display_name = form_name
                comparable_forms.append({
                    'id': result.id,
                    'short_id': result.short_id,
                    'form_name': result.form_name,
                    'created_at': result.created_at,
                    'display_date': display_date,
                    'score_summary': score_summary,
                    'form_display_name': form_display_name,
                })
            except Exception as e:
                logger.error(f"Critical error processing form {result.id}: {str(e)}", exc_info=True)
                comparable_forms.append(self._fallback_comparable_entry(result, form_name, use_display_name=False))
        if len(comparable_forms) != len(results):
            for result in results:
                if result.id not in [f['id'] for f in comparable_forms]:
                    comparable_forms.append(self._fallback_comparable_entry(result, form_name, use_display_name=True))
        return comparable_forms

    def prepare_comparison_data(
        self, 
        form_ids: List[int], 
        user_id: int,
        patient_id: Optional[int] = None,
        is_self_evaluation: bool = True
    ) -> Optional[Dict]:
        """
        Prepare comparison data for multiple form results.
        
        Args:
            form_ids: List of form result IDs to compare (2-4 forms)
            user_id: Professional ID for permission validation
            patient_id: Patient ID if comparing patient forms (None for self-evaluations)
            is_self_evaluation: Whether comparing self-evaluations (True) or patient forms (False)
        
        Returns:
            Dictionary with comparison data:
            {
                'forms': [
                    {
                        'id': int,
                        'short_id': str,
                        'form_name': str,
                        'created_at': datetime,
                        'display_date': str,
                        'form_data': dict,
                        'score_data': dict,  # Processed scores
                        'patient_name': str,
                        'professional_name': str,
                        'is_self_evaluation': bool
                    },
                    ...
                ],
                'form_name': str,
                'form_display_name': str,
                'insights': {
                    'overall_trend': str  # 'improving' | 'declining' | 'stable' (used for header label)
                }
            }
            Returns None if error occurs
        """
        try:
            # Compare distinct results, preserving the requested selection order.
            form_ids = list(dict.fromkeys(form_ids))
            # Validate form count
            if len(form_ids) < 2:
                logger.warning(f"Comparison requires at least 2 forms, got {len(form_ids)}")
                return None
            
            if len(form_ids) > self.MAX_COMPARISON_FORMS:
                logger.warning(f"Comparison limited to {self.MAX_COMPARISON_FORMS} forms, got {len(form_ids)}")
                form_ids = form_ids[:self.MAX_COMPARISON_FORMS]
            
            # Fetch form results
            form_results = []
            form_name = None
            
            for form_id in form_ids:
                form_result = db.session.get(FormResult, form_id)
                if not form_result:
                    logger.warning(f"Form result {form_id} not found")
                    continue
                
                if str(user_id) != form_result.professional_id:
                    logger.warning(f"User {user_id} does not match form {form_id} professional_id")
                    continue
                if is_self_evaluation:
                    if form_result.patient_id is not None:
                        logger.warning(f"Form {form_id} has patient_id but is_self_evaluation=True - skipping")
                        continue
                else:
                    if patient_id is None:
                        logger.warning("Patient form comparison requires patient_id parameter")
                        continue
                    if form_result.patient_id != patient_id:
                        logger.warning(f"Form {form_id} patient_id does not match requested patient_id")
                        continue

                # Ensure form is completed
                if form_result.submission_status != 'completed':
                    logger.warning(f"Form {form_id} is not completed, status: {form_result.submission_status}")
                    continue

                # Same form type
                if form_name is None:
                    form_name = form_result.form_name
                elif form_name != form_result.form_name:
                    logger.warning(f"Form {form_id} is type {form_result.form_name}, expected {form_name}")
                    continue
                
                form_results.append(form_result)
            
            if len(form_results) < 2:
                logger.warning(f"Not enough valid forms to compare: {len(form_results)}")
                return None
            
            # Sort by created_at (oldest first for comparison)
            form_results.sort(key=lambda x: x.created_at)
            
            # Prepare form data
            prepared_forms = []
            for form_result in form_results:
                # Get form answers
                form_data = form_result.get_form_answers()
                
                # Process scores using form-specific scoring
                score_data = self._process_form_scores(form_name, form_data)
                
                # Get patient/professional info
                result_dict = {
                    'id': form_result.id,
                    'short_id': form_result.short_id,
                    'user_identifier': form_result.user_identifier,
                    'form_name': form_result.form_name,
                    'professional_id': form_result.professional_id,
                    'created_at': form_result.created_at,
                    'form_data': form_data,
                    'result_data': form_result.get_result_summary(),
                    'submission_status': form_result.submission_status
                }
                
                patient_name, professional_name, is_self_evaluation = \
                    self.result_template_service.get_patient_and_professional_info(
                        result_dict, 
                        form_result
                    )
                
                # Use ResultTemplateService to prepare full template variables (same as result view)
                # This ensures we have all the data needed to render the full result content
                template_vars = self.result_template_service.prepare_template_vars(
                    result=result_dict,
                    patient_name=patient_name,
                    professional_name=professional_name,
                    is_shared_view=False,
                    is_print_mode=False,
                    include_share_url=False,
                    user_id=user_id,
                    form_result_obj=form_result
                )
                
                # Add comparison-specific fields
                template_vars['display_date'] = self.time_service.format_datetime(
                    form_result.created_at, 
                    'date'
                )
                template_vars['id'] = form_result.id
                template_vars['short_id'] = form_result.short_id
                template_vars['created_at'] = form_result.created_at
                template_vars['is_self_evaluation'] = is_self_evaluation
                template_vars['patient_id'] = form_result.patient_id
                
                prepared_forms.append(template_vars)
            
            # Calculate insights
            insights = self.calculate_insights(prepared_forms, form_name)
            
            # Build comparison chart data (total + detailed line charts) when supported
            comparison_chart = self.get_comparison_chart_data(form_name, prepared_forms)
            
            return {
                'forms': prepared_forms,
                'form_name': form_name,
                'form_display_name': self.result_template_service.get_form_display_name(form_name),
                'insights': insights,
                'comparison_chart': comparison_chart,
            }
            
        except Exception as e:
            logger.error(f"Error preparing comparison data: {str(e)}", exc_info=True)
            return None
    
    def calculate_insights(
        self, 
        forms: List[Dict], 
        form_name: str
    ) -> Dict:
        """
        Compute overall trend for comparison (used for header label only).
        
        Args:
            forms: List of prepared form dictionaries (sorted oldest to newest)
            form_name: Form type (form1, form2, form3, form4)
        
        Returns:
            Dict with 'overall_trend': 'improving' | 'declining' | 'stable'.
            Also includes empty 'improvements', 'declines', 'stable' for API consistency.
        """
        if len(forms) < 2:
            return self._empty_insights()
        if form_name == 'form4':
            return self._calculate_form4_insights(forms)
        config = self._INSIGHT_CONFIG.get(form_name)
        if not config:
            logger.warning(f"Unknown form type for insights: {form_name}")
            return self._empty_insights()
        return self._calculate_total_only_insights(forms, **config)

    # ========================================================================
    # SECTION 1b: COMPARISON CHART DATA (total + detailed line charts)
    # ========================================================================

    def get_comparison_chart_data(
        self,
        form_name: str,
        prepared_forms: List[Dict],
    ) -> Optional[Dict]:
        """
        Build chart data for the comparison line charts (total + detailed).
        Returns None if form type has no chart builder or data is invalid.
        """
        if len(prepared_forms) < 2:
            return None
        builder = self._CHART_BUILDERS.get(form_name)
        if not builder:
            return None
        try:
            return builder(self, prepared_forms)
        except Exception as e:
            logger.warning(f"Comparison chart data for {form_name}: {e}", exc_info=True)
            return None

    def _build_form1_chart_data(self, prepared_forms: List[Dict]) -> Dict:
        """Form1: total = readiness_score (whole numbers, escala 0-14); detailed = 4 subscale_means."""
        dates = [f.get('display_date') or '' for f in prepared_forms]
        total_values = []
        for f in prepared_forms:
            sd = f.get('score_data') or {}
            raw = float(sd.get('readiness_score') or 0)
            total_values.append(round(raw))  # Escala shows whole numbers only
        order = ['precontemplation', 'contemplation', 'action', 'maintenance']
        detailed_series = []
        for key in order:
            values = []
            for f in prepared_forms:
                sd = f.get('score_data') or {}
                means = sd.get('subscale_means') or {}
                values.append(float(means.get(key) or 0))
            detailed_series.append({'key': key, 'values': values})
        return {
            'total': {
                'label': 'Prontidão',
                'y_max': 14,
                'dates': dates,
                'values': total_values,
                'integer_scale': True,
            },
            'detailed': {
                'label': 'Sub-escalas',
                'y_max': 5,
                'dates': dates,
                'series': detailed_series,
                'integer_scale': False,  # subscale means are decimals (e.g. 2.5, 3.7)
            },
        }

    def _build_form2_chart_data(self, prepared_forms: List[Dict]) -> Dict:
        """Form2: total = total_score (18-90); detailed = 6 category_scores (0-15 each)."""
        dates = [f.get('display_date') or '' for f in prepared_forms]
        total_values = []
        for f in prepared_forms:
            sd = f.get('score_data') or {}
            total_values.append(int(sd.get('total_score') or 0))
        category_order = [
            'ambiente_fisico',
            'nutricao_estilo_vida',
            'bem_estar_mental_emocional',
            'realizacao_proposito',
            'atividade_fisica_fitness',
            'sono_repouso',
        ]
        detailed_series = []
        for key in category_order:
            values = []
            for f in prepared_forms:
                sd = f.get('score_data') or {}
                cats = sd.get('category_scores') or {}
                values.append(int(cats.get(key) or 0))
            detailed_series.append({'key': key, 'values': values})
        return {
            'total': {
                'label': 'Pontuação total',
                'y_max': 90,
                'dates': dates,
                'values': total_values,
                'integer_scale': True,
            },
            'detailed': {
                'label': 'Componentes Centrais',
                'y_max': 15,
                'dates': dates,
                'series': detailed_series,
                'integer_scale': True,
            },
        }

    def _build_form3_chart_data(self, prepared_forms: List[Dict]) -> Dict:
        """Form3: total = total_score (0-264); detailed = 14 segment raw_scores (0-28 each)."""
        dates = [f.get('display_date') or '' for f in prepared_forms]
        total_values = []
        for f in prepared_forms:
            sd = f.get('score_data') or {}
            total_values.append(int(sd.get('total_score') or 0))
        segment_order = [
            'cabeça', 'olhos', 'ouvidos', 'nariz', 'boca_garganta', 'pele',
            'coração', 'pulmões', 'trato_digestivo', 'articulações_músculos',
            'energia_atividade', 'mente', 'emoções', 'outros',
        ]
        detailed_series = []
        for key in segment_order:
            values = []
            for f in prepared_forms:
                sd = f.get('score_data') or {}
                segs = sd.get('segment_scores') or {}
                seg = segs.get(key) or {}
                values.append(int(seg.get('raw_score') or 0))
            detailed_series.append({'key': key, 'values': values})
        return {
            'total': {
                'label': 'Pontuação total',
                'y_max': 264,
                'dates': dates,
                'values': total_values,
                'integer_scale': True,
            },
            'detailed': {
                'label': 'Segmentos',
                'y_max': 28,
                'dates': dates,
                'series': detailed_series,
                'integer_scale': True,
            },
        }

    def _build_form4_chart_data(self, prepared_forms: List[Dict]) -> Dict:
        """Form4 (DASS-21): three charts, one per gauge (depression, anxiety, stress), each 0-42 with level coloring."""
        dates = [f.get('display_date') or '' for f in prepared_forms]
        subscale_order = [
            ('depression', 'Depressão'),
            ('anxiety', 'Ansiedade'),
            ('stress', 'Estresse'),
        ]
        charts = []
        for key, label in subscale_order:
            values = []
            for f in prepared_forms:
                sd = f.get('score_data') or {}
                subscales = sd.get('subscales') or {}
                sub = subscales.get(key) or {}
                values.append(int(sub.get('score') or 0))
            charts.append({
                'key': key,
                'label': label,
                'y_max': 42,
                'dates': dates,
                'values': values,
                'integer_scale': True,
            })
        return {'charts': charts}

    # Form-specific chart builders registry (extend for form2, form3, form4)
    _CHART_BUILDERS = {
        'form1': _build_form1_chart_data,
        'form2': _build_form2_chart_data,
        'form3': _build_form3_chart_data,
        'form4': _build_form4_chart_data,
    }

    # ========================================================================
    # SECTION 2: PRIVATE HELPERS
    # ========================================================================

    def _empty_insights(self) -> Dict:
        """Return empty insights structure."""
        return {
            'overall_trend': 'stable',
            'improvements': [],
            'declines': [],
            'stable': []
        }

    def _get_score_summary(self, form_result: FormResult, form_name: str) -> str:
        """Quick score summary for the comparison selection list."""
        try:
            form_data = form_result.get_form_answers()
            if not form_data:
                return "N/A"
            score_data = self._process_form_scores(form_name, form_data)
            if not score_data:
                return "N/A"
            if form_name == 'form1':
                return f"Prontidão: {score_data.get('readiness_score', 0):.1f}"
            if form_name in ('form2', 'form3', 'form4'):
                return f"Total: {score_data.get('total_score', 0)}"
            return "N/A"
        except Exception as e:
            logger.warning(f"Error getting score summary: {str(e)}")
            return "N/A"
    
    _SCORING_MODULE = 'app.blueprints.forms.{}.scoring'

    def _process_form_scores(self, form_name: str, form_data: Dict) -> Optional[Dict]:
        """Process form data through form-specific scoring function."""
        if form_name not in self.VALID_FORM_NAMES:
            logger.warning(f"Unknown form type: {form_name}")
            return None
        try:
            module_path = self._SCORING_MODULE.format(form_name)
            scoring = importlib.import_module(module_path)
            return scoring.calculate_scores(form_data)
        except Exception as e:
            logger.error(f"Error processing scores for {form_name}: {str(e)}", exc_info=True)
            return None
    
    # ========================================================================
    # SECTION 3: OVERALL TREND (Pontuação Total, oldest vs newest → label only)
    # ========================================================================

    def _calculate_form4_insights(self, forms: List[Dict]) -> Dict:
        """Form4 (DASS-21): derive overall_trend from the three subscales (depression, anxiety, stress), not total."""
        if len(forms) < 2:
            return self._empty_insights()
        oldest, newest = forms[0], forms[-1]
        old_scores = oldest.get('score_data', {}) or {}
        new_scores = newest.get('score_data', {}) or {}
        subscales = old_scores.get('subscales', {}), new_scores.get('subscales', {})
        if not subscales[0] or not subscales[1]:
            return self._empty_insights()
        # Lower is better for DASS; threshold to ignore tiny changes
        change_threshold = 2
        improved = 0
        worsened = 0
        for key in ('depression', 'anxiety', 'stress'):
            old_val = int((subscales[0].get(key) or {}).get('score') or 0)
            new_val = int((subscales[1].get(key) or {}).get('score') or 0)
            change = new_val - old_val
            if change <= -change_threshold:
                improved += 1
            elif change >= change_threshold:
                worsened += 1
        if improved > worsened:
            overall_trend = 'improving'
        elif worsened > improved:
            overall_trend = 'declining'
        else:
            overall_trend = 'stable'
        return {
            'overall_trend': overall_trend,
            'improvements': [],
            'declines': [],
            'stable': [],
        }

    def _calculate_total_only_insights(
        self,
        forms: List[Dict],
        total_key: str,
        higher_is_better: bool,
        stable_threshold: float,
        change_threshold: float,
    ) -> Dict:
        """Compute overall_trend from total score (oldest vs newest). Returns label-only structure.
        Uses explicit bands: improving/declining when |change| >= change_threshold; else stable.
        """
        if len(forms) < 2:
            return self._empty_insights()
        oldest, newest = forms[0], forms[-1]
        old_scores = oldest.get('score_data', {})
        new_scores = newest.get('score_data', {})
        if not old_scores or not new_scores:
            return self._empty_insights()
        old_total = old_scores.get(total_key, 0)
        new_total = new_scores.get(total_key, 0)
        change = new_total - old_total
        if higher_is_better:
            if change >= change_threshold:
                overall_trend = 'improving'
            elif change <= -change_threshold:
                overall_trend = 'declining'
            else:
                overall_trend = 'stable'
        else:
            if change <= -change_threshold:
                overall_trend = 'improving'
            elif change >= change_threshold:
                overall_trend = 'declining'
            else:
                overall_trend = 'stable'
        return {
            'overall_trend': overall_trend,
            'improvements': [],
            'declines': [],
            'stable': []
        }
