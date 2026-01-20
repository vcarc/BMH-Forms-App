import pandas as pd
from app import db
from app.models import User, CVSMember
import logging
from app.email_service import send_email
from app.services.time_service import TimeService

def update_cvs_members(file_path=None, df=None):
    """Update CVS members from a CSV file or DataFrame."""
    try:
        if file_path:
            df = pd.read_csv(file_path)
        elif df is None:
            raise ValueError("Either file_path or df must be provided")

        required_columns = ['ID DAV', 'CPF', 'Nome do Profissional']
        if not all(col in df.columns for col in required_columns):
            raise ValueError("CSV must contain 'ID DAV', 'CPF', and 'Nome do Profissional' columns")

        # Process each row
        results = {
            'success': [],
            'errors': [],
            'total': len(df),
            'processed': 0,
            'failed': 0
        }

        for _, row in df.iterrows():
            try:
                # Clean and validate data
                id_dav = str(row['ID DAV']).strip() if pd.notna(row['ID DAV']) else None
                cpf = str(row['CPF']).strip()
                full_name = str(row['Nome do Profissional']).strip()

                # Check if member already exists
                member = CVSMember.query.filter_by(cpf=cpf).first()
                if member:
                    # Update existing member
                    member.full_name = full_name
                    member.cpf = cpf
                    member.id_dav = id_dav
                else:
                    # Create new member
                    member = CVSMember(
                        full_name=full_name,
                        cpf=cpf,
                        id_dav=id_dav
                    )
                    db.session.add(member)

                # If there's a User account with this CPF, update their CVS member status
                user = User.query.filter_by(cpf=cpf).first()
                if user:
                    user.is_cvs_member = True

                results['success'].append(f"Membro {full_name} ({cpf}) processado com sucesso")
                results['processed'] += 1

            except Exception as e:
                results['errors'].append(f"Erro ao processar {row.get('Nome do Profissional', 'unknown')}: {str(e)}")
                results['failed'] += 1

        db.session.commit()
        return results

    except Exception as e:
        logging.error(f"Error in update_cvs_members: {str(e)}")
        db.session.rollback()
        raise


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