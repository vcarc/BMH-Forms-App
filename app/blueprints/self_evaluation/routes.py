from flask import render_template, request, redirect, url_for, session, flash
from app.logging_config import UNEXPECTED_ERROR
from app.services.form_status_service import FORMS_NOT_CREATED
from app.blueprints.self_evaluation import bp
from app.services.form_status_service import FormStatusService
from app.models import User
from app import db
import logging
import secrets

logger = logging.getLogger(__name__)

@bp.route('/', methods=['GET'])
def self_evaluation():
    """Display form selection page for Paciente Zero."""
    if 'user_email' not in session or 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return redirect(url_for('auth.login'))
    
    return render_template('self_evaluation/self_evaluation.html', js_files=['components/Search'])


@bp.route('/start', methods=['POST'])
def start():
    """
    Start Paciente Zero by creating forms and redirecting to first form.
    
    This route checks if forms were previously completed before creating new ones.
    If completed forms exist, shows a confirmation page asking if user wants to do them again.
    """
    if 'user_email' not in session or 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    selected_forms = request.form.getlist('forms')
    force_resend = request.form.get('force_resend') == 'true'
    
    if not selected_forms:
        flash('Por favor, selecione pelo menos um formulário.', 'error')
        return redirect(url_for('self_evaluation.self_evaluation'))
    
    # Validate form names
    valid_form_names = ['form1', 'form2', 'form3', 'form4']
    selected_forms = [f for f in selected_forms if f in valid_form_names]
    
    if not selected_forms:
        flash('Formulários selecionados são inválidos.', 'error')
        return redirect(url_for('self_evaluation.self_evaluation'))
    
    # Check form statuses (unless force_resend is True)
    if not force_resend:
        from app.models import FormResult
        
        service = FormStatusService()
        
        # Check for pending forms (user started but didn't finish)
        # PENDING forms should be continued from dashboard, not replaced
        # Only check if ALL selected forms are pending (not just some)
        # Use FormStatusService shared query helper to avoid duplication
        all_pending = FormStatusService.query_self_evaluation_forms(
            professional_id=user_id,
            form_names=selected_forms,
            statuses=['pending'],
            order_by_created_desc=False
        )
        pending_forms = all_pending
        
        # Debug: Log what we found with detailed info
        logger.info(f"Self-eval start: user_id={user_id}, selected_forms={selected_forms}")
        logger.info(f"Self-eval start: Found {len(pending_forms)} pending forms")
        for pf in pending_forms:
            logger.info(f"Self-eval start: Pending form - name={pf.form_name}, status={pf.submission_status}, id={pf.id}")
        
        # If ALL selected forms are pending, redirect to dashboard (they should continue from there)
        # If only some are pending, we'll handle them separately (create new for non-pending, continue pending from dashboard)
        if pending_forms and len(pending_forms) > 0:
            # Double-check: verify all are actually pending
            actual_pending = [f for f in pending_forms if f.submission_status == 'pending']
            if len(actual_pending) == 0:
                logger.warning(f"Self-eval start: Query returned forms but none are actually pending! Skipping redirect.")
            else:
                pending_form_names = {f.form_name for f in actual_pending}
                selected_forms_set = set(selected_forms)
                logger.info(f"Self-eval start: pending_form_names={pending_form_names}, selected_forms_set={selected_forms_set}")
                # Only redirect if ALL selected forms have pending versions
                if pending_form_names == selected_forms_set:
                    logger.info(f"Self-eval start: All selected forms are pending, redirecting to dashboard")
                    flash('Você já tem avaliações em andamento. Continue a partir do dashboard.', 'info')
                    return redirect(url_for('dashboard.index'))
                else:
                    logger.info(f"Self-eval start: Some forms pending ({pending_form_names}), some not ({selected_forms_set - pending_form_names}). Continuing with form creation.")
        
        # Check for completed forms (user finished these)
        # COMPLETED forms should show confirmation before creating new ones
        previously_completed = service.check_previously_completed_self_evaluation_forms(
            professional_id=user_id,
            form_names=selected_forms
        )
        
        # If any forms were previously completed, show confirmation page
        if previously_completed:
            # Get professional name for display
            professional = db.session.get(User, user_id)
            professional_name = professional.full_name if professional and professional.full_name else "Você"
            
            # Store data in session for confirmation page
            session['self_eval_pending_forms'] = {
                'selected_forms': selected_forms,
                'force_resend': False
            }
            session['self_eval_submission_token'] = secrets.token_urlsafe(16)
            
            return render_template(
                'forms_management/form_resend_confirm.html',
                patient_name=professional_name,  # Reuse patient_name variable name for template compatibility
                recipient_email=None,  # Not used for self-evaluations
                previously_sent_info=previously_completed,
                new_forms_names=[],
                is_self_evaluation=True
            )
        
        # CANCELLED forms and NONE (first time) will fall through to create forms directly
        # CANCELLED forms will be replaced by create_forms_for_professional (no confirmation needed)
    
    # No previously completed forms, or force_resend is True - create forms directly
    try:
        service = FormStatusService()
        success, form_tokens, error = service.create_forms_for_professional(
            user_id, selected_forms
        )
        
        if not success:
            db.session.rollback()
            flash(error if error == FORMS_NOT_CREATED else f'Erro ao criar formulários: {error}', 'error')
            return redirect(url_for('self_evaluation.self_evaluation'))
        
        # Clear form sessions for the forms being created to ensure clean state
        # This prevents old session data from interfering with new form instances
        # For self-evaluations, clear by form_name (since each new form gets a new token)
        from app.blueprints.forms.session_service import FormSessionService
        for form_name in selected_forms:
            FormSessionService.clear_session(form_name)
        
        # Get the first form to redirect to
        if form_tokens:
            first_form_name = selected_forms[0]
            first_form_token = form_tokens[0]
            
            # Also clear any existing session for this specific token to ensure clean state
            FormSessionService.clear_session_by_token(first_form_name, first_form_token)
            
            # Redirect directly to form intro (like "comecar")
            return redirect(url_for(
                f'{first_form_name}.intro',
                token=first_form_token,
                prof=user_id
            ))
        else:
            flash('Erro ao criar formulários.', 'error')
            return redirect(url_for('self_evaluation.self_evaluation'))
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error starting Paciente Zero: {str(e)}")
        flash('Erro ao iniciar Paciente Zero. Tente novamente.', 'error')
        return redirect(url_for('self_evaluation.self_evaluation'))


@bp.route('/confirm', methods=['POST'])
def confirm():
    """
    Handle confirmation to proceed with self-evaluation after checking completed forms.
    
    This route is called from the confirmation page when user confirms they want
    to do the evaluation again.
    """
    if 'user_email' not in session or 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    
    # Get form data from session
    pending_forms = session.get('self_eval_pending_forms')
    if not pending_forms:
        flash('Sessão expirada. Por favor, tente novamente.', 'error')
        return redirect(url_for('self_evaluation.self_evaluation'))
    
    selected_forms = pending_forms.get('selected_forms', [])
    
    if not selected_forms:
        flash('Nenhum formulário selecionado.', 'error')
        return redirect(url_for('self_evaluation.self_evaluation'))
    
    # Clear session data
    session.pop('self_eval_pending_forms', None)
    session.pop('self_eval_submission_token', None)
    
    # Create forms for professional using FormStatusService
    try:
        service = FormStatusService()
        success, form_tokens, error = service.create_forms_for_professional(
            user_id, selected_forms
        )
        
        if not success:
            db.session.rollback()
            flash(error if error == FORMS_NOT_CREATED else f'Erro ao criar formulários: {error}', 'error')
            return redirect(url_for('self_evaluation.self_evaluation'))
        
        # Clear form sessions for the forms being created to ensure clean state
        # This prevents old session data from interfering with new form instances
        # For self-evaluations, clear by form_name (since each new form gets a new token)
        from app.blueprints.forms.session_service import FormSessionService
        for form_name in selected_forms:
            FormSessionService.clear_session(form_name)
        
        # Get the first form to redirect to
        if form_tokens:
            first_form_name = selected_forms[0]
            first_form_token = form_tokens[0]
            
            # Also clear any existing session for this specific token to ensure clean state
            FormSessionService.clear_session_by_token(first_form_name, first_form_token)
            
            # Redirect directly to form intro
            return redirect(url_for(
                f'{first_form_name}.intro',
                token=first_form_token,
                prof=user_id
            ))
        else:
            flash('Erro ao criar formulários.', 'error')
            return redirect(url_for('self_evaluation.self_evaluation'))
            
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error confirming Paciente Zero: {str(e)}")
        flash('Erro ao iniciar Paciente Zero. Tente novamente.', 'error')
        return redirect(url_for('self_evaluation.self_evaluation'))


@bp.route('/cancel', methods=['POST'])
def cancel_forms():
    """
    Cancel pending self-evaluation forms.
    
    Uses FormStatusService.cancel_forms which handles both patient and self-evaluation forms.
    This route is specifically for self-evaluations but reuses the service method.
    """
    if 'user_email' not in session or 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    
    # Get form IDs from request
    form_ids_raw = request.form.get('formIds')
    if form_ids_raw:
        try:
            form_ids = [int(id.strip()) for id in form_ids_raw.split(',') if id.strip()]
        except ValueError:
            flash('Identificadores de formulários inválidos.', 'error')
            return redirect(url_for('dashboard.index'))
    else:
        flash('Nenhum formulário especificado para cancelar.', 'warning')
        return redirect(url_for('dashboard.index'))
    
    if not form_ids:
        flash('Nenhum formulário para cancelar.', 'warning')
        return redirect(url_for('dashboard.index'))
    
    # Use FormStatusService to cancel forms (works for both patient and self-evaluation)
    try:
        service = FormStatusService()
        success, result_data, error = service.cancel_forms(form_ids, user_id)
        
        if success:
            cancelled_count = result_data['cancelled_count']
            if cancelled_count == 1:
                flash('Avaliação cancelada com sucesso. Você não poderá mais acessá-la.', 'success')
            else:
                flash(f'{cancelled_count} avaliações canceladas com sucesso. Você não poderá mais acessá-las.', 'success')
        else:
            flash('Não foi possível cancelar as avaliações. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao cancelar avaliações: {error}', 'error')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error cancelling self-evaluation forms: {str(e)}")
        flash('Erro ao cancelar avaliações. Tente novamente.', 'error')
    
    return redirect(url_for('dashboard.index'))


@bp.route('/delete', methods=['POST'])
def delete_forms():
    """
    Delete self-evaluation forms (completed or cancelled).
    
    Uses FormStatusService.delete_forms which handles both patient and self-evaluation forms.
    This route is specifically for self-evaluations but reuses the service method.
    """
    if 'user_email' not in session or 'user_id' not in session:
        flash('Por favor, faça login para acessar esta página.', 'error')
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    
    # Get form IDs from request (can be from delete-batch modal or delete-single)
    form_ids_raw = request.form.get('formIds') or request.form.get('form_ids')
    short_id = request.form.get('short_id') or request.form.get('delete_id')
    
    form_ids = []
    
    # If short_id provided, convert to form_id
    if short_id:
        from app.models import FormResult
        form_result = FormResult.query.filter_by(short_id=short_id).first()
        if form_result and str(form_result.professional_id) == str(user_id):
            # Verify it's a self-evaluation (patient_id is None)
            if form_result.patient_id is None:
                form_ids = [form_result.id]
            else:
                flash('Você não tem permissão para excluir esta avaliação.', 'error')
                return redirect(url_for('dashboard.index'))
        else:
            flash('Avaliação não encontrada.', 'error')
            return redirect(url_for('dashboard.index'))
    elif form_ids_raw:
        # Parse comma-separated form IDs
        try:
            form_ids = [int(id.strip()) for id in form_ids_raw.split(',') if id.strip()]
        except ValueError:
            flash('Identificadores de formulários inválidos.', 'error')
            return redirect(url_for('dashboard.index'))
        
        # Verify all forms are self-evaluations and belong to the user
        from app.models import FormResult
        forms = FormResult.query.filter(FormResult.id.in_(form_ids)).all()
        for form in forms:
            if str(form.professional_id) != str(user_id) or form.patient_id is not None:
                flash('Você não tem permissão para excluir estas avaliações.', 'error')
                return redirect(url_for('dashboard.index'))
    else:
        flash('Nenhum formulário especificado para excluir.', 'warning')
        return redirect(url_for('dashboard.index'))
    
    if not form_ids:
        flash('Nenhum formulário para excluir.', 'warning')
        return redirect(url_for('dashboard.index'))
    
    # Use FormStatusService to delete forms (works for both patient and self-evaluation)
    try:
        service = FormStatusService()
        success, result_data, error = service.delete_forms(form_ids, user_id, is_admin=False)
        
        if success:
            deleted_count = result_data['total_count']
            if deleted_count == 1:
                flash('Avaliação excluída com sucesso.', 'success')
            else:
                flash(f'{deleted_count} avaliações excluídas com sucesso.', 'success')
        else:
            flash('Não foi possível excluir as avaliações. Tente novamente.' if error == UNEXPECTED_ERROR else f'Erro ao excluir avaliações: {error}', 'error')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error deleting self-evaluation forms: {str(e)}")
        flash('Erro ao excluir avaliações. Tente novamente.', 'error')
    
    return redirect(url_for('dashboard.index'))

