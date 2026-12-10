from flask import render_template, url_for, session, request
from app.email_service import send_email
from app.models import User, Patient, FormResult
from datetime import datetime, timezone
from hmac import compare_digest
from app.services.time_service import TimeService
from app.blueprints.admin.decorators import current_user_is_admin
from .pdf_utils import generate_pdf_attachment_from_url


def is_internal_request():
    """Whether this request was made from the machine the application runs on (its own PDF renderer), not on behalf of a client.

    It looks at the connecting peer, not at request.remote_addr: ProxyFix replaces that with the first X-Forwarded-For value, which anything that can
    reach the application port can write.
    """
    peer = request.environ.get('werkzeug.proxy_fix.orig', {}).get('REMOTE_ADDR', request.remote_addr)
    return peer in ['127.0.0.1', 'localhost']


def check_result_access(form_result, allow_internal_request=False):
    """
    Check if the current request has access to a form result.
    
    Args:
        form_result: FormResult object to check access for
        allow_internal_request: If True, allow localhost requests (for PDF generation)
    
    Returns:
        tuple: (is_authorized: bool, is_shared_view: bool, token: str or None, share_id: str or None)
    """
    # Check for token/share_id parameters (for shared results)
    token = request.args.get('token')
    share_id = request.args.get('share_id')
    
    # Allow internal requests from Playwright (localhost) for PDF generation
    internal = allow_internal_request and is_internal_request()
    
    is_authorized = False
    is_shared_view = False
    
    if internal:
        is_authorized = True
    elif 'user_id' in session:
        user_id = session.get('user_id')
        is_admin = current_user_is_admin()
        if is_admin or str(user_id) == form_result.professional_id:
            is_authorized = True
    elif token:
        # Legacy share_token validation
        # Constant-time comparison on bytes (accepts any characters; a result without a legacy token never matches).
        if form_result.share_token and compare_digest(form_result.share_token.encode(), token.encode()):
            is_authorized = True
            is_shared_view = True
    elif share_id:
        # New share_id validation (OTP verified)
        verified_shares = session.get('verified_shares', {})
        if share_id in verified_shares:
            expires_at = datetime.fromisoformat(verified_shares[share_id])
            expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at > TimeService.get_current_utc() and form_result.share_id == share_id:
                is_authorized = True
                is_shared_view = True
    
    # Return token/share_id only if this is a shared view
    return_token = token if (is_shared_view and token) else None
    return_share_id = share_id if (is_shared_view and share_id) else None
    
    return is_authorized, is_shared_view, return_token, return_share_id

def send_result_email_with_pdf(recipient_email, result, user, share_url, attach_pdf=False, form_result_obj=None):
    """Send result link via email to patient with optional PDF attachment."""
    # Use centralized service for form display name
    from app.services.result_template_service import ResultTemplateService
    form_display_name = ResultTemplateService.get_form_display_name(result['form_name'])
    
    # Check if this is a self-evaluation
    is_self_evaluation = False
    if form_result_obj:
        is_self_evaluation = form_result_obj.patient_id is None
    elif result.get('patient_id') is None:
        is_self_evaluation = True
    
    # Find the patient associated with this result
    patient = None
    if not is_self_evaluation:
        patient = Patient.query.filter_by(email=result['user_identifier']).first()
    
    # For self-evaluation, use professional name; otherwise use patient name
    if is_self_evaluation:
        patient_name = user.full_name if user else result['user_identifier']
        patient_first_name = user.full_name.split()[0] if user and user.full_name else ''
    else:
        patient_name = patient.name if patient else result['user_identifier']
        patient_first_name = patient.name.split()[0] if patient and patient.name else ''
    
    # Render email template
    html_body = render_template('results/emails/result_share.html',
                              user=user,
                              share_url=share_url,
                              patient_first_name=patient_first_name,
                              form_display_name=form_display_name)
    
    # Generate PDF attachment if requested
    pdf_attachment = None
    if attach_pdf:
        try:
            print(f"[EMAIL] PDF attachment requested for form {result['form_name']} (self-eval: {is_self_evaluation})")
            
            # Use simple URL-based PDF generation (like Cmd+P)
            short_id = result.get('short_id')
            if not short_id:
                print("[EMAIL] ERROR: No short_id found in result")
                pdf_attachment = None
            else:
                # Generate PDF attachment (self-evaluation is handled internally via URL)
                pdf_attachment = generate_pdf_attachment_from_url(short_id, patient_name, form_display_name)
            
            if pdf_attachment:
                print(f"[EMAIL] PDF successfully generated and attached to email")
            else:
                print(f"[EMAIL] PDF attachment generation failed")
            
        except Exception as e:
            print(f"[EMAIL] Error generating and attaching PDF: {str(e)}")
            import traceback
            print(f"[EMAIL] Traceback: {traceback.format_exc()}")
            # Continue sending email without attachment
            pdf_attachment = None
    
    # Send email using the existing email functionality
    subject = 'Resultado - 360BMH'
    return send_email(subject=subject,
                     recipients=[recipient_email],
                     html_body=html_body,
                     attachments=[pdf_attachment] if pdf_attachment else None,
                     reply_to=user.email if user else None)