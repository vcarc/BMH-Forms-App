from flask import render_template, url_for
from app.email_service import send_email
from app.models import User, Patient
from datetime import datetime
from .pdf_utils import generate_pdf_attachment_from_url

def send_result_email_with_pdf(recipient_email, result, user, share_url, attach_pdf=False):
    """Send result link via email to patient with optional PDF attachment."""
    # Get form display name
    if result['form_name'] == 'form1':
        form_display_name = 'Escala de Estágios de Mudança'
    elif result['form_name'] == 'form2':
        form_display_name = 'Roda da Saúde'
    elif result['form_name'] == 'form3':
        form_display_name = 'Rastreamento Metabólico'
    elif result['form_name'] == 'form4':
        form_display_name = 'DASS-21'
    else:
        form_display_name = result['form_name'].capitalize()
    
    # Find the patient associated with this result
    patient = Patient.query.filter_by(email=result['user_identifier']).first()
    patient_name = patient.name if patient else result['user_identifier']
    
    # Get patient first name for email personalization
    patient_first_name = patient.name.split()[0] if patient and patient.name else ''
    
    # Get form display name
    form_names = {
        'form1': 'Escala de Estágios de Mudança',
        'form2': 'Roda da Saúde',
        'form3': 'Rastreamento Metabólico',
        'form4': 'DASS-21'
    }
    form_display_name = form_names.get(result['form_name'], result['form_name'])
    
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
            print(f"[EMAIL] PDF attachment requested for form {result['form_name']}")
            
            # Use simple URL-based PDF generation (like Cmd+P)
            short_id = result.get('short_id')
            if not short_id:
                print("[EMAIL] ERROR: No short_id found in result")
                pdf_attachment = None
            else:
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
    subject = f'Resultado do Formulário: {form_display_name}'
    return send_email(subject=subject,
                     recipients=[recipient_email],
                     html_body=html_body,
                     attachments=[pdf_attachment] if pdf_attachment else None,
                     reply_to=user.email if user else None)

 