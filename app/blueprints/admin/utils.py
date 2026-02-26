import logging
from app.email_service import send_email
from app.services.time_service import TimeService


def send_test_email(recipient_email, custom_subject=None, custom_settings=None):
    """
    Send a test email to verify email configuration.
    
    Args:
        recipient_email: Email address to send test email to
        custom_subject: Optional custom subject line (defaults to '360BMH - Teste de Email')
        custom_settings: Optional custom email settings dict
    
    Returns:
        bool: True if email sent successfully, False otherwise
    """
    # Get custom subject if provided, otherwise use default
    subject = custom_subject or '360BMH - Teste de Email'
    
    # Email body with custom configuration details if used
    config_info = ""
    if custom_settings:
        config_info = f" (usando configuração personalizada: {custom_settings['MAIL_SERVER']}:{custom_settings['MAIL_PORT']})"
    
    # Email body - using the original simple format
    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #333333; line-height: 1.5;">
        <h2>Teste de Email</h2>
        <p>Este é um email de teste enviado em {TimeService.format_datetime(TimeService.get_current_utc(), 'datetime-full')} UTC{config_info}.</p>
        <p>Se você está recebendo este email, a configuração de email está funcionando corretamente.</p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
        <p style="font-size: 12px; color: #666; margin: 0;">
            Atenciosamente,<br>
            Equipe 360BMH / Casa dos Insights
        </p>
    </body>
    </html>
    """
    
    return send_email(
        subject=subject,
        recipients=[recipient_email],
        html_body=html_body,
        custom_settings=custom_settings
    ) 