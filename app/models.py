from app import db
from app import models
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
import json

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    cpf = db.Column(db.String(14), unique=True, nullable=False)
    full_name = db.Column(db.String(150), nullable=False)
    password_hash = db.Column(db.String(256))
    is_cvs_member = db.Column(db.Boolean, default=False)
    is_admin = db.Column(db.Boolean, default=False)
    is_confirmed = db.Column(db.Boolean, default=False)
    confirmation_token = db.Column(db.String(100), nullable=True)
    token_expiration = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
        
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)
    
    def __repr__(self):
        return f'<User {self.email}>'

class FormResult(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_identifier = db.Column(db.String(128), nullable=False)
    form_name = db.Column(db.String(64), nullable=False)
    form_data = db.Column(db.Text, nullable=True)
    result_data = db.Column(db.Text, nullable=True)
    professional_id = db.Column(db.String(128), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    share_token = db.Column(db.String(100), nullable=True, unique=True)
    last_email_sent = db.Column(db.DateTime, nullable=True)
    
    def __repr__(self):
        return f'<FormResult {self.id}: {self.form_name} for {self.user_identifier}>'

class CVSMember(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    id_dav = db.Column(db.String(50), nullable=True)  # To store the ID DAV from the CSV
    cpf = db.Column(db.String(14), unique=True, nullable=False)
    full_name = db.Column(db.String(150), nullable=False)
    last_updated = db.Column(db.DateTime, default=datetime.utcnow)
    imported = db.Column(db.Boolean, default=True)
    
    def __repr__(self):
        return f'<CVSMember {self.full_name}>'

class Form(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    
    def __repr__(self):
        return f'<Form {self.name}>'

class Patient(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=True)
    professional_id = db.Column(db.String(128), nullable=True)
    form_token = db.Column(db.String(100), nullable=True)
    last_form_sent = db.Column(db.DateTime, nullable=True)
    forms_in_progress = db.Column(db.Text, nullable=True)  # JSON list of forms in progress
    forms_completed = db.Column(db.Text, nullable=True)    # JSON list of completed forms
    
    def get_completed_forms(self):
        """Get list of completed form names"""
        if not self.forms_completed:
            return []
        try:
            return json.loads(self.forms_completed)
        except:
            return []
    
    def get_forms_in_progress(self):
        """Get list of forms in progress"""
        if not self.forms_in_progress:
            return []
        try:
            return json.loads(self.forms_in_progress)
        except:
            return []
    
    def is_form_completed(self, form_name):
        """Check if a specific form is completed"""
        return form_name in self.get_completed_forms()
    
    def are_all_forms_completed(self):
        """Check if all required forms are completed"""
        completed = self.get_completed_forms()
        required = self.get_forms_in_progress()
        return len(completed) == len(required) and all(form in completed for form in required)
    
    def mark_form_completed(self, form_name):
        """Mark a form as completed"""
        completed = self.get_completed_forms()
        if form_name not in completed:
            completed.append(form_name)
            self.forms_completed = json.dumps(completed)
            db.session.add(self)
            db.session.commit()
    
    def __repr__(self):
        return f'<Patient {self.name}>'

class UserResponse(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_identifier = db.Column(db.String(128), nullable=False)
    form_name = db.Column(db.String(64), nullable=False)
    question_id = db.Column(db.Integer, nullable=False)
    answer = db.Column(db.String(128), nullable=False)
    professional_id = db.Column(db.String(128), nullable=True)

    def __repr__(self):
        return f'<UserResponse {self.user_identifier} - {self.form_name} - Q{self.question_id}>'