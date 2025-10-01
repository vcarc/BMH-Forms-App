from flask import render_template
from app.email_service import send_email, get_patient_first_name
from app.models import OTPCode
from datetime import datetime, timedelta, timezone
from app.services.time_service import TimeService
import random


def send_otp_email(email, otp):
    """Send OTP code via email for shared result verification"""
    # Get patient first name automatically
    patient_first_name = get_patient_first_name(email)
    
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
    """Generate a 6-digit OTP code"""
    return ''.join(random.choices('0123456789', k=6))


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