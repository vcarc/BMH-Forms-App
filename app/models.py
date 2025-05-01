from app import db, login_manager
from app import models
from werkzeug.security import generate_password_hash, check_password_hash
from flask_login import UserMixin
from datetime import datetime
import json
import uuid

@login_manager.user_loader
def load_user(id):
    return User.query.get(int(id))

class User(UserMixin, db.Model):
    """User model for authentication and professional information."""
    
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
    
    def get_id(self):
        """Return the user ID as a unicode string."""
        return str(self.id)
    
    @property
    def is_active(self):
        """True, as all users are active."""
        return True
    
    @property
    def is_authenticated(self):
        """Return True if the user is authenticated."""
        return True
    
    @property
    def is_anonymous(self):
        """False, as anonymous users aren't supported."""
        return False
    
    def __repr__(self):
        return f'<User {self.email}>'

class FormResult(db.Model):
    __tablename__ = 'form_result'
    
    id = db.Column(db.Integer, primary_key=True)
    form_name = db.Column(db.String(50), nullable=False)
    form_data = db.Column(db.Text)  # Changed from db.JSON to db.Text
    result_data = db.Column(db.Text)  # Added result_data field
    user_identifier = db.Column(db.String(255), nullable=False)  # email or other identifier
    professional_id = db.Column(db.String(50))  # ID of the professional who administered the form
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    share_token = db.Column(db.String(100), nullable=True, unique=True)
    share_id = db.Column(db.String(36), nullable=True, unique=True)  # New UUID field
    last_email_sent = db.Column(db.DateTime, nullable=True)
    submission_status = db.Column(db.String(20), default='pending')  # Values: 'pending', 'completed', 'cancelled'
    recipient_email = db.Column(db.String(255), nullable=True)  # Email of the intended recipient
    
    # Add relationship to email log
    email_logs = db.relationship('ResultEmailLog', backref='form_result', lazy=True)
    
    @property
    def form_data_dict(self):
        """Get form_data as a dictionary"""
        if not self.form_data:
            return None
        try:
            return json.loads(self.form_data)
        except json.JSONDecodeError:
            return None
            
    @form_data_dict.setter
    def form_data_dict(self, value):
        """Set form_data from a dictionary"""
        if value is None:
            self.form_data = None
        else:
            self.form_data = json.dumps(value)
            
    @property
    def result_data_dict(self):
        """Get result_data as a dictionary"""
        if not self.result_data:
            return None
        try:
            return json.loads(self.result_data)
        except json.JSONDecodeError:
            return None
            
    @result_data_dict.setter
    def result_data_dict(self, value):
        """Set result_data from a dictionary"""
        if value is None:
            self.result_data = None
        else:
            self.result_data = json.dumps(value)
    
    def generate_share_id(self):
        """Generate a new UUID for sharing"""
        self.share_id = str(uuid.uuid4())
        return self.share_id
    
    @classmethod
    def check_and_cancel_expired_forms(cls):
        """
        Automatically check and update status of expired forms.
        Forms that have been pending for more than 24 hours are marked as cancelled.
        Forms that have been cancelled for more than 48 hours are deleted.
        This should be called from a scheduled task or before form processing.
        """
        try:
            from datetime import timedelta
            
            # Calculate cutoff times
            cutoff_time_24h = datetime.utcnow() - timedelta(hours=24)
            cutoff_time_48h = datetime.utcnow() - timedelta(hours=48)
            
            # Find all pending forms older than 24 hours
            expired_forms = cls.query.filter(
                cls.submission_status == 'pending',
                cls.created_at < cutoff_time_24h
            ).all()
            
            # Update their status to 'cancelled'
            for form in expired_forms:
                form.submission_status = 'cancelled'
            
            # Find all cancelled forms older than 48 hours
            forms_to_delete = cls.query.filter(
                cls.submission_status == 'cancelled',
                cls.created_at < cutoff_time_48h
            ).all()
            
            # Delete forms that have been cancelled for more than 48 hours
            for form in forms_to_delete:
                db.session.delete(form)
            
            # Commit all changes at once
            if expired_forms or forms_to_delete:
                db.session.commit()
                print(f"Cancelled {len(expired_forms)} expired forms, deleted {len(forms_to_delete)} old cancelled forms")
            
            return len(expired_forms), len(forms_to_delete)
        except Exception as e:
            db.session.rollback()
            print(f"Error processing expired forms: {str(e)}")
            return 0, 0
    
    def __repr__(self):
        return f'<FormResult {self.id}: {self.form_name} for {self.user_identifier}>'

class ResultEmailLog(db.Model):
    __tablename__ = 'result_email_log'
    
    id = db.Column(db.Integer, primary_key=True)
    result_id = db.Column(db.Integer, db.ForeignKey('form_result.id'), nullable=False)
    email = db.Column(db.String(128), nullable=False)
    sent_at = db.Column(db.DateTime, default=datetime.utcnow)
    professional_id = db.Column(db.String(128), nullable=False)
    
    def __repr__(self):
        return f'<ResultEmailLog {self.id}: Result {self.result_id} to {self.email}>'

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
    email = db.Column(db.String(120), nullable=False)
    professional_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    last_form_sent = db.Column(db.DateTime)
    last_form1_sent = db.Column(db.DateTime)  # Escala de Estágios de Mudança
    last_form2_sent = db.Column(db.DateTime)  # Roda da Saúde
    last_form3_sent = db.Column(db.DateTime)  # Rastreamento Metabólico
    last_form4_sent = db.Column(db.DateTime)  # DASS-21
    form_token = db.Column(db.String(100), nullable=True)
    forms_in_progress = db.Column(db.Text, nullable=True)  # JSON list of forms in order they should be completed
    forms_completed = db.Column(db.Text, nullable=True)    # JSON list of completed forms
    all_forms_completed = db.Column(db.Boolean, nullable=False, default=False)
    
    def get_completed_forms(self):
        """Get list of completed form names"""
        if not self.forms_completed:
            return []
        try:
            return json.loads(self.forms_completed)
        except json.JSONDecodeError:
            return []
    
    def get_forms_in_progress(self):
        """Get list of forms in progress in their original selection order"""
        if not self.forms_in_progress:
            return []
        try:
            return json.loads(self.forms_in_progress)
        except json.JSONDecodeError:
            return []
    
    def get_next_form(self):
        """Get the next form that needs to be completed"""
        completed = self.get_completed_forms()
        in_progress = self.get_forms_in_progress()
        
        for form in in_progress:
            if form not in completed:
                return form
        return None
    
    def get_form_progress(self):
        """Get current form completion progress"""
        completed = self.get_completed_forms()
        in_progress = self.get_forms_in_progress()
        
        if not in_progress:
            return {'current': 0, 'total': 0}
            
        return {
            'current': len(completed),
            'total': len(in_progress),
            'is_complete': len(completed) == len(in_progress)
        }
    
    def mark_form_completed(self, form_name):
        """Mark a form as completed and update progress"""
        completed = self.get_completed_forms()
        in_progress = self.get_forms_in_progress()
        
        if form_name not in completed and form_name in in_progress:
            completed.append(form_name)
            self.forms_completed = json.dumps(completed)
            
            # Check if all forms are completed
            if len(completed) == len(in_progress):
                self.all_forms_completed = True
            
            db.session.add(self)
            db.session.commit()
            
            return True
        return False
    
    def reset_form_state(self, selected_forms):
        """Reset form state with new selected forms"""
        self.forms_completed = json.dumps([])
        self.forms_in_progress = json.dumps(selected_forms)
        self.all_forms_completed = False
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

class OTPCode(db.Model):
    __tablename__ = 'otp_codes'
    
    id = db.Column(db.Integer, primary_key=True)
    share_id = db.Column(db.String(36), db.ForeignKey('form_result.share_id'))
    code = db.Column(db.String(6), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False)
    
    def is_valid(self):
        """Check if OTP is still valid"""
        return not self.is_used and datetime.utcnow() <= self.expires_at
        
    def mark_as_used(self):
        """Mark OTP as used"""
        self.is_used = True
        db.session.commit()