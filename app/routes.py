from flask import Blueprint, render_template, request, redirect, url_for, session, flash
import requests
import boto3
from botocore.exceptions import ClientError
from config import Config

main = Blueprint('main', __name__)

@main.route('/', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        # Comment out the API call for testing
        """
        try:
            response = requests.post(
                f"{Config.API_BASE_URL}/login",
                json={'email': email, 'password': password},
                headers={'Authorization': f'Bearer {Config.API_KEY}'}
            )

            if response.status_code == 200:
                session['user_email'] = email
                return redirect(url_for('main.form_selection'))
            else:
                flash('Invalid credentials. Please try again.', 'error')
        except requests.exceptions.RequestException:
            flash('Error connecting to the server. Please try again later.', 'error')
        """
        
        # For testing purposes, allow any email/password combination
        session['user_email'] = email  # Set the email in the session directly
        
        # Redirect to form selection after "successful" login
        return redirect(url_for('main.form_selection'))

    return render_template('login.html')

@main.route('/form-selection', methods=['GET', 'POST'])
def form_selection():
    if 'user_email' not in session:
        return redirect(url_for('main.login'))

    if request.method == 'POST':
        selected_forms = request.form.getlist('forms')
        recipient_email = request.form.get('recipient_email')

        if not selected_forms or not recipient_email:
            flash('Please select at least one form and a recipient.', 'error')
            return redirect(url_for('main.form_selection'))

        form_links = [f"https://your-form-domain.com/form/{form_id}" for form_id in selected_forms]

        try:
            ses_client = boto3.client('ses',
                aws_access_key_id=Config.AWS_ACCESS_KEY,
                aws_secret_access_key=Config.AWS_SECRET_KEY,
                region_name=Config.AWS_REGION
            )

            email_body = "Bom dia,\n\nComplete os formulários a seguir:\n\n"
            email_body += "\n".join(form_links)

            response = ses_client.send_email(
                Source=session['user_email'],
                Destination={'ToAddresses': [recipient_email]},
                Message={
                    'Subject': {
                        'Data': 'Formulários para preenchimento',
                        'Charset': 'UTF-8'
                    },
                    'Body': {
                        'Text': {
                            'Data': email_body,
                            'Charset': 'UTF-8'
                        }
                    }
                }
            )
            flash('Email sent successfully!', 'success')
        except ClientError as e:
            flash(f'Error sending email: {str(e)}', 'error')

        return redirect(url_for('main.form_selection'))

    try:
        response = requests.get(
            f"{Config.API_BASE_URL}/people",
            headers={'Authorization': f'Bearer {Config.API_KEY}'}
        )
        people = response.json() if response.status_code == 200 else []
    except requests.exceptions.RequestException:
        people = []
        flash('Error fetching people list from server.', 'error')

    return render_template('form_selection.html', people=people)

@main.route('/logout')
def logout():
    # Clear the session to log out the user
    session.clear()
    # Redirect to login page
    return redirect(url_for('main.login'))
