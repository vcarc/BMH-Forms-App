import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr
import logging
from flask import current_app
from datetime import datetime
from app.models import Patient

def is_email_configured(settings=None):
    """Check if email configuration is properly set up"""
    if settings:
        return bool(settings.get('MAIL_SERVER') and 
                   settings.get('MAIL_PORT') and 
                   settings.get('MAIL_USERNAME') and 
                   settings.get('MAIL_PASSWORD'))
    return bool(current_app.config['MAIL_SERVER'] and 
               current_app.config['MAIL_PORT'] and 
               current_app.config['MAIL_USERNAME'] and 
               current_app.config['MAIL_PASSWORD'])

def send_email(subject, recipients, html_body, custom_settings=None, attachments=None, reply_to=None):
    """Send an email using either default or custom settings with optional attachments and reply-to"""
    try:
        # Use either custom settings or app config
        settings = custom_settings or current_app.config
        
        # Check if email is configured
        if not is_email_configured(settings):
            logging.error("Email is not configured properly.")
            return False
            
        # Log email configuration for debugging
        logging.info(f"Sending email to {recipients}")
        logging.info(f"MAIL_SERVER: {settings['MAIL_SERVER']}")
        logging.info(f"MAIL_PORT: {settings['MAIL_PORT']}")
        logging.info(f"MAIL_USERNAME exists: {bool(settings['MAIL_USERNAME'])}")
        logging.info(f"MAIL_DEFAULT_SENDER: {settings['MAIL_DEFAULT_SENDER']}")
        if reply_to:
            logging.info(f"Reply-To: {reply_to}")
        
        # Create the email content with properly formatted From header
        msg = MIMEMultipart()
        msg['From'] = formataddr(("360BMH", settings['MAIL_DEFAULT_SENDER']))
        msg['To'] = ", ".join(recipients)
        msg['Subject'] = subject
        
        # Add Reply-To header if professional email is provided
        if reply_to:
            msg['Reply-To'] = reply_to
        
        # Add HTML version
        msg.attach(MIMEText(html_body, 'html'))
        
        # Add attachments if provided
        if attachments:
            for attachment in attachments:
                if attachment:  # Skip None attachments
                    msg.attach(attachment)
                    logging.info("PDF attachment added to email")
        
        # Connect to the SMTP server
        server = smtplib.SMTP(settings['MAIL_SERVER'], settings['MAIL_PORT'])
        
        # Enable TLS if configured
        if settings.get('MAIL_USE_TLS', True):
            server.starttls()
        
        # Login with credentials
        server.login(settings['MAIL_USERNAME'], settings['MAIL_PASSWORD'])
        
        # Send the email
        server.send_message(msg)
        server.quit()
        
        logging.info(f"Email sent successfully to {recipients}")
        return True
        
    except Exception as e:
        logging.error(f"Error sending email: {str(e)}")
        return False


def get_patient_first_name(email_or_identifier):
    """Get patient's first name from email or identifier"""
    try:
        patient = Patient.query.filter_by(email=email_or_identifier).first()
        if patient and patient.name:
            return patient.name.split()[0]
        return ''
    except Exception as e:
        logging.error(f"Error getting patient first name: {str(e)}")
        return '' 