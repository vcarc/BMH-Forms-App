"""
ResultTemplateService - Centralized service for preparing form result template variables.
Eliminates code duplication across different result viewing functions.
"""

from flask import url_for, session
from app.models import Patient, User
from app import db
from app.extensions import cache
import logging

logger = logging.getLogger(__name__)


class ResultTemplateService:
    """Service for preparing template variables for form result views."""
    
    # Form display name mapping
    FORM_DISPLAY_NAMES = {
        'form1': 'Escala de Estágios de Mudança',
        'form2': 'Roda da Saúde', 
        'form3': 'Rastreamento Metabólico',
        'form4': 'DASS-21'
    }
    
    @staticmethod
    def get_form_display_name(form_name):
        """Get standardized form display name."""
        # Check cache first (static data - safe to cache)
        cache_key = f"form_display_name:{form_name}"
        cached_name = cache.get(cache_key)
        if cached_name:
            return cached_name
        
        # Get display name
        display_name = ResultTemplateService.FORM_DISPLAY_NAMES.get(form_name, form_name.capitalize())
        
        # Cache it (static data - never changes)
        cache.set(cache_key, display_name, timeout=3600)  # 1 hour
        logger.debug(f"Cached form display name for {form_name}")
        
        return display_name
    
    @staticmethod
    def prepare_template_vars(result, patient_name, professional_name, 
                            is_shared_view=False, is_print_mode=False, 
                            include_share_url=False, user_id=None, form_result_obj=None):
        """
        Prepare template variables for any result view.
        
        Args:
            result: Dictionary with form result data
            patient_name: Name of the patient
            professional_name: Name of the professional
            is_shared_view: Whether this is a shared view (affects template behavior)
            is_print_mode: Whether this is for PDF generation
            include_share_url: Whether to include share URL in template vars
            user_id: Current user ID (for permission checks)
            form_result_obj: FormResult object (for share URL generation)
        
        Returns:
            Dictionary with all template variables needed for result rendering
        """
        form_name = result['form_name']
        
        # Base template variables (include form_name so partials can use result.form_name in compare view)
        template_vars = {
            'result': result,
            'form_name': form_name,
            'patient_name': patient_name,
            'professional_name': professional_name,
            'form_display_name': ResultTemplateService.get_form_display_name(form_name),
            'form_data': result['form_data'] if result['form_data'] else {},
            'is_shared_view': is_shared_view,
            'is_print_mode': is_print_mode
        }
        
        # Add form-specific processing
        ResultTemplateService._add_form_specific_vars(template_vars, form_name, result)
        
        # Add share URL if requested and user has permission
        if include_share_url and form_result_obj and user_id:
            ResultTemplateService._add_share_url(template_vars, form_result_obj, user_id)
        
        # Add patient email if available
        if not is_shared_view:
            ResultTemplateService._add_patient_email(template_vars, result)
        
        return template_vars
    
    @staticmethod
    def _add_form_specific_vars(template_vars, form_name, result):
        """Add form-specific template variables and processing."""
        
        if form_name == 'form1':
            ResultTemplateService._process_form1(template_vars, result)
        elif form_name == 'form2':
            ResultTemplateService._process_form2(template_vars, result)
        elif form_name == 'form3':
            ResultTemplateService._process_form3(template_vars, result)
        elif form_name == 'form4':
            ResultTemplateService._process_form4(template_vars, result)
    
    @staticmethod
    def _process_form1(template_vars, result):
        """Process form1 (Escala de Estágios de Mudança) specific variables."""
        from app.blueprints.forms.form1.questions import QUESTIONS
        from app.blueprints.forms.form1.scoring import QUESTION_MAPPING, OMIT_QUESTIONS, process_responses
        from app.blueprints.forms.utils import format_readiness_score
        
        template_vars.update({
            'questions': QUESTIONS,
            'subscale_mapping': QUESTION_MAPPING,
            'omit_questions': OMIT_QUESTIONS,
            'format_readiness_score': format_readiness_score
        })
        
        # Process form data through scoring module - single source of truth
        if result['form_data']:
            latest_result_data = process_responses(result['form_data'])
            template_vars.update({
                'score_data': latest_result_data['scores']
            })
        else:
            # No form data available - scoring module cannot process
            template_vars.update({
                'score_data': None
            })
    
    @staticmethod
    def _process_form2(template_vars, result):
        """Process form2 (Roda da Saúde) specific variables."""
        from app.blueprints.forms.form2.questions import QUESTIONS
        from app.blueprints.forms.form2.scoring import process_responses
        
        template_vars.update({
            'questions': QUESTIONS
        })
        
        # Process form data through scoring module - single source of truth
        if result['form_data']:
            latest_result_data = process_responses(result['form_data'])
            template_vars.update({
                'score_data': latest_result_data['scores']
            })
        else:
            # No form data available - scoring module cannot process
            template_vars.update({
                'score_data': None
            })
    
    @staticmethod
    def _process_form3(template_vars, result):
        """Process form3 (Rastreamento Metabólico) specific variables."""
        from app.blueprints.forms.form3.questions import QUESTIONS, CATEGORIES
        from app.blueprints.forms.form3.scoring import process_responses
        
        template_vars.update({
            'questions': QUESTIONS,
            'categories': CATEGORIES
        })
        
        # Process form data through scoring module - single source of truth
        if result['form_data']:
            latest_result_data = process_responses(result['form_data'])
            template_vars.update({
                'score_data': latest_result_data['scores']
            })
        else:
            # No form data available - scoring module cannot process
            template_vars.update({
                'score_data': None
            })
    
    @staticmethod
    def _process_form4(template_vars, result):
        """Process form4 (DASS-21) specific variables."""
        from app.blueprints.forms.form4.questions import QUESTIONS
        from app.blueprints.forms.form4.scoring import process_responses
        
        template_vars.update({
            'questions': QUESTIONS
        })
        
        # Process form data through scoring module - single source of truth
        if result.get('form_data'):
            try:
                latest_result_data = process_responses(result['form_data'])
                template_vars.update({
                    'score_data': latest_result_data['scores']
                })
            except Exception as e:
                print(f"Form4 scoring error: {e}")
                template_vars.update({
                    'score_data': None
                })
        else:
            # No form data available - scoring module cannot process
            template_vars.update({
                'score_data': None
            })
    
    @staticmethod
    def _add_share_url(template_vars, form_result_obj, user_id):
        """Add share URL if user has permission."""
        is_professional = str(user_id) == form_result_obj.professional_id
        from app.blueprints.admin.decorators import current_user_is_admin  # imported here: the admin blueprint imports this service
        is_admin = current_user_is_admin()
        
        if is_professional or is_admin:
            if not form_result_obj.share_id:
                form_result_obj.generate_share_id()
                db.session.commit()
            
            share_url = url_for('shared_results.verify_share', share_id=form_result_obj.share_id, _external=True)
            template_vars["share_url"] = share_url
    
    @staticmethod
    def _add_patient_email(template_vars, result):
        """Add patient email if available."""
        try:
            prof_id = result.get('professional_id')
            if prof_id is None:
                return
            professional_id = int(prof_id) if not isinstance(prof_id, int) else prof_id
        except (TypeError, ValueError):
            return
        patient = Patient.query.filter_by(
            email=result['user_identifier'],
            professional_id=professional_id
        ).first()
        if patient:
            template_vars['patient_email'] = patient.email
    
    @staticmethod
    def get_patient_and_professional_info(result, form_result_obj=None):
        """
        Get patient and professional information for a result.
        
        Args:
            result: Dictionary with form result data
            form_result_obj: FormResult object (optional, for patient lookup)
        
        Returns:
            Tuple of (patient_name, professional_name, is_self_evaluation)
        """
        # Check if this is a self-evaluation (patient_id is None)
        is_self_evaluation = False
        if form_result_obj:
            is_self_evaluation = form_result_obj.patient_id is None
        elif result.get('patient_id') is None:
            is_self_evaluation = True
        
        # Check cache first (names rarely change - safe to cache)
        cache_key = f"patient_professional_names:{result.get('user_identifier', 'unknown')}:{result.get('professional_id', 'unknown')}:{is_self_evaluation}"
        cached_info = cache.get(cache_key)
        if cached_info:
            logger.debug(f"Returning cached patient/professional names")
            return cached_info['patient_name'], cached_info['professional_name'], is_self_evaluation
        
        # Get professional information first (needed for self-evaluations)
        # professional_id is stored as string, but User.id is integer
        professional = None
        if result['professional_id']:
            try:
                professional_id_int = int(result['professional_id'])
                professional = db.session.get(User, professional_id_int)
            except (ValueError, TypeError):
                logger.warning(f"Invalid professional_id format: {result['professional_id']}")
        professional_name = professional.full_name if professional else "Não especificado"
        
        # Get patient information
        patient = None
        if not is_self_evaluation:
            if form_result_obj and form_result_obj.patient_id:
                patient = db.session.get(Patient, form_result_obj.patient_id)
            
            if not patient and result['user_identifier']:
                patient = Patient.query.filter_by(
                    email=result['user_identifier'],
                    professional_id=result['professional_id']
                ).first()
        
        # For self-evaluations, use professional name; otherwise use patient name or email
        if is_self_evaluation:
            patient_name = professional_name
        else:
            patient_name = patient.name if patient else result['user_identifier']
        
        # Cache the names (they rarely change)
        cache.set(cache_key, {
            'patient_name': patient_name,
            'professional_name': professional_name
        }, timeout=1800)  # 30 minutes
        logger.debug(f"Cached patient/professional names")
        
        return patient_name, professional_name, is_self_evaluation
