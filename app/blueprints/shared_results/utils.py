from flask import render_template
from app.email_service import send_email, get_patient_first_name
from app.models import FormResult, OTPCode
from datetime import timedelta, timezone
from app.services.time_service import TimeService
import secrets


def find_shared_result(share_id):
    """The result that a link opens, or None until its professional sends it: sending records the only address that can open it."""
    form_result = FormResult.query.filter_by(share_id=share_id).first()
    return form_result if form_result and form_result.recipient_email else None


def send_otp_email(email, otp, patient_id=None):
    """Send OTP code via email for shared result verification"""
    # Get patient first name automatically
    patient_first_name = get_patient_first_name(patient_id)
    
    # Render email template (using simple version from old_routes.py)
    html_body = render_template('shared_results/emails/otp.html',
                              otp=otp,
                              patient_first_name=patient_first_name)
    
    # Send email using the existing email functionality (subject from old_routes.py)
    subject = 'Código de Verificação - 360BMH'
    return send_email(subject=subject,
                     recipients=[email],
                     html_body=html_body)


def generate_otp_code():
    """Generate a 6-digit OTP code from the operating system's secure generator (leading zeros kept)."""
    return f'{secrets.randbelow(10 ** 6):06d}'


def create_otp_record(share_id, email, otp):
    """Create and save OTP record to database"""
    from app import db
    
    # Invalidate all previous non-used OTPs for this share_id and email combination
    OTPCode.query.filter_by(
        share_id=share_id,
        email=email,
        is_used=False
    ).update({'is_used': True})
    db.session.commit()
    
    # Create new OTP record
    expires_at = TimeService.get_current_utc() + timedelta(minutes=10)
    otp_code = OTPCode(
        share_id=share_id,
        email=email,
        code=otp,
        expires_at=expires_at
    )
    db.session.add(otp_code)
    db.session.commit()
    
    return otp_code


def validate_otp(share_id, email, otp):
    """Validate OTP code"""
    otp_code = OTPCode.query.filter_by(
        share_id=share_id,
        email=email,
        code=otp,
        is_used=False
    ).first()
    
    if not otp_code:
        return False, 'Código inválido ou expirado.'
    
    # Check if OTP is expired
    # Ensure both datetimes are timezone-aware for comparison
    expires_at = otp_code.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < TimeService.get_current_utc():
        return False, 'Código expirado. Por favor, solicite um novo código.'
    
    return True, otp_code


def claim_otp(otp_code):
    """Consume a code in one conditional UPDATE that also enforces its expiry.

    Of any concurrent requests exactly one gets True, and a code that expired after it was looked up is not consumed.
    A code is valid until its expiry instant inclusive, as in validate_otp.
    """
    from app import db
    now = TimeService.to_naive_utc(TimeService.get_current_utc())
    claimed = OTPCode.query.filter(OTPCode.id == otp_code.id, OTPCode.is_used.is_(False),
                                   OTPCode.expires_at >= now).update({'is_used': True}, synchronize_session=False)
    db.session.commit()
    return claimed == 1
