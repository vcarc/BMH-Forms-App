"""
Compare Routes - Routes for comparing form results.

This module handles:
- Selection page for choosing forms to compare
- Comparison view displaying side-by-side results
"""

from flask import render_template, request, redirect, url_for, flash, session, jsonify
from app.blueprints.compare import bp
from app.services.comparison_service import ComparisonService
from app.services.result_template_service import ResultTemplateService
from app.models import Patient
import logging
import uuid

logger = logging.getLogger(__name__)

# Max number of comparison entries to keep in session (FIFO eviction to prevent unbounded growth)
MAX_STORED_COMPARISONS = 10


def _get_user_id_or_redirect():
    """Return (user_id, None) if logged in, else (None, redirect response). Use for HTML routes."""
    if 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return None, redirect(url_for('auth.login'))
    return session['user_id'], None


def _get_user_id_or_401():
    """Return (user_id, None) if logged in, else (None, (json_response, 401)). Use for API routes."""
    if 'user_id' not in session:
        return None, (jsonify({'error': 'Not authenticated'}), 401)
    return session['user_id'], None


def _resolve_patient_id(patient_id_raw, user_id):
    """Resolve patient_id from query/form: int or string (email) -> database id or None."""
    if not patient_id_raw:
        return None
    try:
        return int(patient_id_raw)
    except (ValueError, TypeError):
        patient = Patient.query.filter_by(
            email=patient_id_raw,
            professional_id=user_id
        ).first()
        return patient.id if patient else None


def _redirect_after_compare_error(comparison_id=None, patient_id=None, form_name=None):
    """Redirect after validation error: to view_compare if comparison_id else to select_compare with optional params."""
    if comparison_id:
        return redirect(url_for('compare.view_compare', comparison_id=comparison_id))
    target = url_for('compare.select_compare')
    params = [p for p in (f'patient_id={patient_id}' if patient_id else None, f'form_name={form_name}' if form_name else None) if p]
    if params:
        target += '?' + '&'.join(params)
    return redirect(target)


@bp.route('/')
def select_compare():
    """
    Main comparison selection page - allows selecting patient, form type, and dates.
    
    Query params (optional, for pre-population from dashboard):
        patient_id: Patient ID to pre-select
        form_name: Form type to pre-select (form1, form2, form3, form4)
    
    Returns:
        Rendered selection template with patient, form type, and date selectors
    """
    user_id, err = _get_user_id_or_redirect()
    if err is not None:
        return err

    # Get query params for pre-population (from dashboard button)
    patient_id = _resolve_patient_id(request.args.get('patient_id'), user_id)
    form_name = request.args.get('form_name')
    
    if form_name and form_name not in ComparisonService.VALID_FORM_NAMES:
        form_name = None
    
    is_self_evaluation = patient_id is None
    
    patients = Patient.query.filter_by(professional_id=user_id).order_by(Patient.name).all()
    
    comparison_service = ComparisonService()
    all_comparable_forms = comparison_service.get_all_comparable_forms(
        user_id=user_id,
        is_self_evaluation=is_self_evaluation,
        patient_id=patient_id
    )
    comparable_forms = all_comparable_forms.get(form_name, []) if form_name else []
    
    # Check if we have enough forms to compare (only if form_name is selected)
    if form_name and len(comparable_forms) < 2:
        logger.warning(f"Not enough forms to compare: found {len(comparable_forms)}, need 2")
        flash('Você precisa de pelo menos 2 formulários para comparar resultados.', 'warning')
    
    form_type_options = [
        {'value': fn, 'label': ResultTemplateService.get_form_display_name(fn)}
        for fn in ComparisonService.VALID_FORM_NAMES
    ]
    template_vars = {
        'form_name': form_name,  # May be None if not pre-selected
        'form_display_name': ResultTemplateService.get_form_display_name(form_name) if form_name else None,
        'form_type_options': form_type_options,
        'comparable_forms': comparable_forms,
        'all_comparable_forms': all_comparable_forms,  # All forms grouped by type
        'max_forms': ComparisonService.MAX_COMPARISON_FORMS,
        'patient_id': patient_id,  # May be None for self-evaluation
        'is_self_evaluation': is_self_evaluation,
        'patients': patients  # All patients for the selector
    }
    
    return render_template('compare/comparativo.html', **template_vars)


@bp.route('', methods=['POST'])
def create_compare():
    """
    Create a new comparison - accepts POST with selected form IDs.
    Generates a unique comparison ID and redirects to the comparison view.
    
    Returns:
        Redirect to comparison view with unique ID
    """
    user_id, err = _get_user_id_or_redirect()
    if err is not None:
        return err

    # Get form IDs and context from request
    form_ids_str = request.form.get('form_ids', '')
    patient_id = request.form.get('patient_id', type=int)
    is_self_evaluation = request.form.get('is_self_evaluation', 'true').lower() == 'true'
    selected_form_type = request.form.get('selected_form_type') or request.form.get('form_name')  # form_name comes from select page
    comparison_id = request.form.get('comparison_id')
    
    if selected_form_type and selected_form_type in ComparisonService.VALID_FORM_NAMES and not form_ids_str and not comparison_id:
        return _redirect_after_compare_error(None, patient_id, selected_form_type)
    
    # Parse form IDs
    form_ids = []
    if form_ids_str:
        try:
            form_ids = [int(sid.strip()) for sid in form_ids_str.split(',') if sid.strip()]
        except ValueError:
            flash('IDs de formulário inválidos.', 'error')
            return _redirect_after_compare_error(comparison_id, patient_id, selected_form_type)
    
    if len(form_ids) < 2:
        if len(form_ids) == 0:
            flash('Nenhuma data selecionada.', 'error')
        else:
            flash('Você deve selecionar mais de uma data para comparar resultados.', 'error')
        return _redirect_after_compare_error(comparison_id, patient_id, selected_form_type)
    
    if len(form_ids) > ComparisonService.MAX_COMPARISON_FORMS:
        flash(f'Máximo de {ComparisonService.MAX_COMPARISON_FORMS} formulários podem ser comparados.', 'error')
        return _redirect_after_compare_error(comparison_id, patient_id, selected_form_type)
    
    # Generate unique comparison ID
    comparison_id = str(uuid.uuid4())
    
    # Store comparison parameters in session (will be used by view_compare)
    if 'comparisons' not in session:
        session['comparisons'] = {}
    if 'comparison_ids' not in session:
        session['comparison_ids'] = list(session['comparisons'].keys())

    session['comparisons'][comparison_id] = {
        'form_ids': form_ids,
        'patient_id': patient_id,
        'is_self_evaluation': is_self_evaluation,
        'user_id': user_id
    }
    session['comparison_ids'].append(comparison_id)

    # Cap stored comparisons (FIFO) so session does not grow unbounded
    while len(session['comparison_ids']) > MAX_STORED_COMPARISONS:
        old_id = session['comparison_ids'].pop(0)
        session['comparisons'].pop(old_id, None)

    session.modified = True

    logger.info(f"Created comparison {comparison_id} for user {user_id} with {len(form_ids)} forms")
    
    # Redirect to comparison view with unique ID
    return redirect(url_for('compare.view_compare', comparison_id=comparison_id))


@bp.route('/api/comparable-forms')
def api_comparable_forms():
    """
    API endpoint to get comparable forms for a given patient and form type.
    
    Query params:
        patient_id: Optional patient ID (if not provided, returns self-evaluation forms)
        form_name: Form type (form1, form2, form3, form4)
    
    Returns:
        JSON response with list of comparable forms
    """
    user_id, err = _get_user_id_or_401()
    if err is not None:
        return err[0], err[1]

    patient_id = _resolve_patient_id(request.args.get('patient_id'), user_id)
    form_name = request.args.get('form_name')
    if not form_name or form_name not in ComparisonService.VALID_FORM_NAMES:
        return jsonify({'error': 'Invalid form_name'}), 400
    
    is_self_evaluation = patient_id is None
    
    # Get comparable forms
    comparison_service = ComparisonService()
    comparable_forms = comparison_service.get_comparable_forms(
        user_id=user_id,
        form_name=form_name,
        is_self_evaluation=is_self_evaluation,
        patient_id=patient_id
    )
    
    return jsonify({
        'forms': comparable_forms,
        'count': len(comparable_forms)
    })


@bp.route('/<uuid:comparison_id>')
def view_compare(comparison_id):
    """
    Comparison view - display side-by-side comparison.
    
    Args:
        comparison_id: Unique identifier for this comparison (UUID format)
    
    Returns:
        Rendered comparison template with side-by-side results
    """
    # Convert UUID to string for session lookup
    comparison_id = str(comparison_id)

    user_id, err = _get_user_id_or_redirect()
    if err is not None:
        return err

    # Retrieve comparison data from session
    if 'comparisons' not in session or comparison_id not in session['comparisons']:
        flash('Comparação não encontrada ou expirada.', 'error')
        return redirect(url_for('compare.select_compare'))
    
    comparison_params = session['comparisons'][comparison_id]
    
    # Verify user owns this comparison
    if comparison_params['user_id'] != user_id:
        flash('Você não tem permissão para acessar esta comparação.', 'error')
        return redirect(url_for('dashboard.index'))
    
    form_ids = comparison_params['form_ids']
    patient_id = comparison_params.get('patient_id')
    is_self_evaluation = comparison_params.get('is_self_evaluation', True)
    
    # Prepare comparison data
    comparison_service = ComparisonService()
    comparison_data = comparison_service.prepare_comparison_data(
        form_ids=form_ids,
        user_id=user_id,
        patient_id=patient_id,
        is_self_evaluation=is_self_evaluation
    )
    
    if not comparison_data:
        flash('Erro ao preparar dados para comparação. Verifique se todos os formulários são válidos e completos.', 'error')
        # Clean up invalid comparison and keep comparison_ids in sync
        session['comparisons'].pop(comparison_id, None)
        if 'comparison_ids' in session and comparison_id in session['comparison_ids']:
            session['comparison_ids'].remove(comparison_id)
        session.modified = True
        return redirect(url_for('dashboard.index'))

    forms = comparison_data['forms']

    all_comparable_forms = comparison_service.get_all_comparable_forms(
        user_id=user_id,
        is_self_evaluation=is_self_evaluation,
        patient_id=patient_id
    )
    comparable_forms = all_comparable_forms.get(comparison_data['form_name'], [])
    
    # Create JSON-serializable version of forms data for JavaScript
    # Extract only the data needed for chart initialization
    forms_json_data = []
    for form in forms:
        form_json = {
            'id': form.get('id'),
            'score_data': form.get('score_data', {}),
            # Add any other serializable data needed for charts
        }
        forms_json_data.append(form_json)
    
    # Prepare template variables
    template_vars = {
        'forms': forms,
        'forms_json': forms_json_data,  # JSON-serializable version for JavaScript
        'form_name': comparison_data['form_name'],
        'form_display_name': comparison_data['form_display_name'],
        'insights': comparison_data['insights'],
        'comparison_chart': comparison_data.get('comparison_chart'),  # For total + detailed line charts
        'time_service': comparison_service.time_service,
        'max_forms': ComparisonService.MAX_COMPARISON_FORMS,
        'comparison_id': comparison_id,
        'comparable_forms': comparable_forms,  # All available forms for dropdown (current form type)
        'all_comparable_forms': all_comparable_forms,  # All forms grouped by form type
        'patient_id': patient_id,
        'is_self_evaluation': is_self_evaluation,
    }
    
    return render_template('compare/view.html', **template_vars)
