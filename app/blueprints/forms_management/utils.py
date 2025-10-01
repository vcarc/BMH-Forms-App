from flask import render_template
from app.email_service import send_email
import logging
from app.models import FormResult

def is_email_configured():
    """Check if email configuration is properly set up"""
    from app.email_service import is_email_configured as check_email_config
    return check_email_config()

def get_form_info(patient):
    """Get information about forms and their timestamps for a patient"""
    form_info = {
        'form1': {'name': 'Escala de Estágios de Mudança', 'timestamp': None},
        'form2': {'name': 'Roda da Saúde', 'timestamp': None},
        'form3': {'name': 'Rastreamento Metabólico', 'timestamp': None},
        'form4': {'name': 'DASS-21', 'timestamp': None}
    }
    
    if patient:
        # Get the most recent FormResult for each form type
        for form_name in ['form1', 'form2', 'form3', 'form4']:
            latest_form = FormResult.query.filter_by(
                patient_id=patient.id,
                form_name=form_name
            ).order_by(FormResult.created_at.desc()).first()
            
            if latest_form:
                form_info[form_name]['timestamp'] = latest_form.created_at
        
        # Debug: Print form timestamps from FormResult
        print(f"DEBUG: Patient {patient.name} form timestamps from FormResult:")
        for form_name, info in form_info.items():
            print(f"DEBUG: {form_name}: {info['timestamp']}")
    else:
        print("DEBUG: No patient provided to get_form_info")
    
    return form_info

def send_forms_email(recipient_email, patient_name, selected_forms, form_links, professional_name, professional_email=None):
    """Send email with form links to the patient"""
    if not is_email_configured():
        logging.error("Email is not configured properly. Cannot send forms email.")
        return False

    try:
        # Get patient's first name for personalized greeting
        patient_first_name = patient_name.split()[0] if patient_name else "Paciente"
        
        # Create form list for email template (relocated from old_routes.py)
        form_names = {
            'form1': 'Escala de Estágios de Mudança',
            'form2': 'Roda da Saúde',
            'form3': 'Rastreamento Metabólico',
            'form4': 'DASS-21'
        }
        
        forms_list = "\n".join(f"- {form_names.get(form, form)}" for form in selected_forms)
        
        # Debug email content
        print(f"DEBUG: Email to {recipient_email}")
        print(f"DEBUG: Form count: {len(selected_forms)}")
        print(f"DEBUG: First form link: {form_links[0]}")
        print(f"DEBUG: Forms list: {forms_list}")
        
        # Render email template
        html_body = render_template('forms_management/emails/send_forms.html',
                                  patient_first_name=patient_first_name,
                                  form_link=form_links[0],
                                  forms_list=forms_list,
                                  form_count=len(selected_forms),
                                  professional_name=professional_name)
        
        # Send email using the centralized email functionality (subject from old_routes.py)
        subject = f"{'Avaliações' if len(selected_forms) > 1 else 'Avaliação'} para preenchimento - BMH"
        return send_email(subject=subject,
                         recipients=[recipient_email],
                         html_body=html_body,
                         reply_to=professional_email)
        
    except Exception as e:
        logging.error(f"Error sending forms email: {str(e)}")
        return False 
        subject = f"{'Avaliações' if len(selected_forms) > 1 else 'Avaliação'} para preenchimento - BMH"
        return send_email(subject=subject,
                         recipients=[recipient_email],
                         html_body=html_body,
                         reply_to=professional_email)
        
    except Exception as e:
        logging.error(f"Error sending forms email: {str(e)}")
        return False 
        subject = f"{'Avaliações' if len(selected_forms) > 1 else 'Avaliação'} para preenchimento - BMH"
        return send_email(subject=subject,
                         recipients=[recipient_email],
                         html_body=html_body,
                         reply_to=professional_email)
        
    except Exception as e:
        logging.error(f"Error sending forms email: {str(e)}")
        return False 