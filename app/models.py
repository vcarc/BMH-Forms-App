from app.extensions import db
from flask_login import LoginManager, UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
import json
import uuid
from datetime import timedelta

# TimeService will be imported lazily to avoid circular imports

# Initialize login manager here
login_manager = LoginManager()

@login_manager.user_loader
def load_user(id):
    return db.session.get(User, int(id))

class User(UserMixin, db.Model):
    """User model for authentication and professional information."""
    
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=True)
    cpf = db.Column(db.String(14), unique=True, nullable=False)
    full_name = db.Column(db.String(150), nullable=False)
    password_hash = db.Column(db.String(256))
    is_cvs_member = db.Column(db.Boolean, default=False)
    is_admin = db.Column(db.Boolean, default=False)
    is_confirmed = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    is_preregistered = db.Column(db.Boolean, default=False)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return bool(self.password_hash) and check_password_hash(self.password_hash, password)
    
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

class EmailVerificationToken(db.Model):
    """Model for storing email verification tokens separately from password reset tokens"""
    __tablename__ = 'email_verification_tokens'
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    token = db.Column(db.String(100), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False)
    used_at = db.Column(db.DateTime, nullable=True)
    
    # Relationship to user
    user = db.relationship('User', backref='email_verification_tokens')
    
    def __init__(self, user_id, token, expires_at):
        self.user_id = user_id
        self.token = token
        self.expires_at = expires_at
    
    def is_valid(self):
        """Check if token is valid (not expired and not used)"""
        from app.services.time_service import TimeService
        current_utc = TimeService.get_current_utc()
        
        # Ensure expires_at is timezone-aware for comparison
        if self.expires_at.tzinfo is None:
            # If timezone-naive, assume it's UTC (legacy data)
            expires_at_utc = self.expires_at.replace(tzinfo=current_utc.tzinfo)
        else:
            expires_at_utc = self.expires_at
        
        return not self.is_used and current_utc < expires_at_utc
    
    def mark_as_used(self):
        """Mark token as used"""
        self.is_used = True
        self.used_at = __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc()
        db.session.commit()
    
    @classmethod
    def cleanup_expired_tokens(cls, days_to_keep=30):
        """Remove expired or used tokens older than specified days"""
        from app.services.time_service import TimeService
        current_utc = TimeService.get_current_utc()
        cutoff_date = current_utc - timedelta(days=days_to_keep)
        
        # Normalize to naive datetimes for database comparison (MySQL stores naive datetimes)
        current_utc_naive = TimeService.to_naive_utc(current_utc)
        cutoff_date_naive = TimeService.to_naive_utc(cutoff_date)
        
        expired_tokens = cls.query.filter(
            db.or_(
                cls.expires_at < current_utc_naive,  # Expired tokens
                cls.is_used == True,  # Used tokens
                cls.created_at < cutoff_date_naive  # Old tokens
            )
        ).all()
        
        for token in expired_tokens:
            db.session.delete(token)
        
        if expired_tokens:
            db.session.commit()
        
        return len(expired_tokens)
    
    @classmethod
    def invalidate_user_tokens(cls, user_id):
        """Invalidate all email verification tokens for a user"""
        tokens = cls.query.filter_by(user_id=user_id, is_used=False).all()
        for token in tokens:
            token.mark_as_used()
        return len(tokens)
    
    def __repr__(self):
        return f'<EmailVerificationToken {self.id} for user {self.user_id}>'

class FormResult(db.Model):
    __tablename__ = 'form_result'
    
    id = db.Column(db.Integer, primary_key=True)
    form_name = db.Column(db.String(50), nullable=False)
    form_data = db.Column(db.Text)  # Changed from db.JSON to db.Text
    result_data = db.Column(db.Text)  # Added result_data field
    user_identifier = db.Column(db.String(255), nullable=False)  # email or other identifier
    professional_id = db.Column(db.String(50))  # ID of the professional who administered the form
    created_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    share_token = db.Column(db.String(100), nullable=True, unique=True)
    share_id = db.Column(db.String(36), nullable=True, unique=True)  # New UUID field
    last_email_sent = db.Column(db.DateTime, nullable=True)
    submission_status = db.Column(db.String(20), default='pending')  # Values: 'pending', 'completed', 'cancelled'
    recipient_email = db.Column(db.String(255), nullable=True)  # Email of the intended recipient
    
    short_id = db.Column(db.String(8), unique=True, nullable=False, index=True)  # URL-friendly short identifier
    
    # NEW: Add patient_id field for clean architecture
    patient_id = db.Column(db.Integer, db.ForeignKey('patient.id'), nullable=True)
    
    # NEW: Add form_token field for individual form instance tokens
    form_token = db.Column(db.String(100), nullable=True, unique=True)
    
    # Add relationship to email log
    email_logs = db.relationship('ResultEmailLog', backref='form_result', lazy=True)
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.short_id:
            self.short_id = self.generate_short_id()
    
    def generate_short_id(self):
        """Generate a unique 8-character short ID for URL-friendly identifiers"""
        import secrets
        import hashlib
        
        while True:
            timestamp = str(int(__import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc().timestamp()))
            random_data = secrets.token_hex(4)
            combined = f"{timestamp}{random_data}"
            hash_obj = hashlib.sha256(combined.encode()).hexdigest()
            short_id = hash_obj[:8]
            
            # Check if this short_id already exists
            if not FormResult.query.filter_by(short_id=short_id).first():
                return short_id
    
    @classmethod
    def get_by_short_id(cls, short_id):
        """Get a FormResult by its short_id"""
        return cls.query.filter_by(short_id=short_id).first()
    
    @classmethod
    def get_by_form_token(cls, form_token):
        """Get FormResult by its unique form token."""
        return cls.query.filter_by(form_token=form_token).first()
    
    def get_form_answers(self):
        from app.models import UserResponse
        import json
        
        # Try to get answers from UserResponse table first (new approach)
        # Use form_token if available to get specific form instance answers
        query = UserResponse.query.filter_by(
            user_identifier=self.user_identifier,
            form_name=self.form_name,
            professional_id=self.professional_id
        )
        
        # If this FormResult has a form_token, filter by it to get specific instance answers
        if self.form_token:
            query = query.filter_by(form_token=self.form_token)
        
        responses = query.all()
        
        if responses:
            answers = {}
            for response in responses:
                answers[str(response.question_id)] = response.answer
            return answers
        
        # Fallback: try to get answers from old JSON data (for forms completed before JSON removal)
        if self.form_data:
            try:
                # Try parsing as JSON first
                parsed_data = json.loads(self.form_data)
                return parsed_data
            except (json.JSONDecodeError, TypeError):
                # If not JSON, return empty dict
                return {}
        
        # Also check if result_data contains form answers (some old forms stored everything there)
        if self.result_data:
            try:
                # Try parsing as JSON first
                result_json = json.loads(self.result_data)
            except (json.JSONDecodeError, TypeError):
                try:
                    # Try parsing as Python dictionary
                    import ast
                    result_json = ast.literal_eval(self.result_data)
                except (ValueError, SyntaxError):
                    result_json = None
            
            if result_json:
                # Look for form answers in various places in the result_data
                if 'form_data' in result_json:
                    return result_json['form_data']
                elif 'answers' in result_json:
                    return result_json['answers']
                # For form1, we can reconstruct answers from subscale_scores
                elif 'scores' in result_json and 'subscale_scores' in result_json['scores']:
                    return self._reconstruct_form1_answers(result_json['scores']['subscale_scores'])
        
        return {}
    
    def _reconstruct_form1_answers(self, subscale_scores):
        """Reconstruct form1 answers from subscale scores for backward compatibility"""
        answers = {}
        question_num = 1
        
        # Reconstruct answers from subscale scores
        # The original form1 has questions mapped to subscales
        for subscale, scores in subscale_scores.items():
            for score in scores:
                answers[str(question_num)] = str(score)
                question_num += 1
        
        return answers
    
    
    def get_result_summary(self):
        """Get result summary (simple string or basic data, no JSON)"""
        if not self.result_data:
            return None
        return self.result_data  # Just return as simple text
    
    def generate_share_id(self):
        """Generate a unique share ID for this form result"""
        import uuid
        self.share_id = str(uuid.uuid4())
        return self.share_id
    
    def __repr__(self):
        return f'<FormResult {self.id}: {self.form_name} for {self.user_identifier}>'

class ResultEmailLog(db.Model):
    __tablename__ = 'result_email_log'
    
    id = db.Column(db.Integer, primary_key=True)
    result_id = db.Column(db.Integer, db.ForeignKey('form_result.id'), nullable=False)
    email = db.Column(db.String(128), nullable=False)
    sent_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    professional_id = db.Column(db.String(128), nullable=False)
    
    def __repr__(self):
        return f'<ResultEmailLog {self.id}: Result {self.result_id} to {self.email}>'

class CVSMember(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    id_dav = db.Column(db.String(50), nullable=True)  # To store the ID DAV from the CSV
    cpf = db.Column(db.String(14), unique=True, nullable=False)
    full_name = db.Column(db.String(150), nullable=False)
    last_updated = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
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
    form_token = db.Column(db.String(100), nullable=True)
    
    # NEW: Add relationship to FormResult
    form_results = db.relationship('FormResult', backref='patient', lazy='dynamic')
    
    def __repr__(self):
        return f'<Patient {self.name}>'

class UserResponse(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_identifier = db.Column(db.String(128), nullable=False)
    form_name = db.Column(db.String(64), nullable=False)
    question_id = db.Column(db.Integer, nullable=False)
    answer = db.Column(db.String(128), nullable=False)
    professional_id = db.Column(db.String(128), nullable=True)
    form_token = db.Column(db.String(100), nullable=True)  # Link to specific form instance
    
    def __repr__(self):
        return f'<UserResponse {self.user_identifier}:{self.form_name}:{self.question_id}>'

class OTPCode(db.Model):
    __tablename__ = 'otp_codes'
    
    id = db.Column(db.Integer, primary_key=True)
    share_id = db.Column(db.String(36), db.ForeignKey('form_result.share_id'))
    code = db.Column(db.String(6), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False)
    
    def is_valid(self):
        """Check if OTP is still valid"""
        return not self.is_used and __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc() <= self.expires_at
        
    def mark_as_used(self):
        """Mark OTP as used"""
        self.is_used = True
        db.session.commit()

class PasswordResetToken(db.Model):
    """Model for storing password reset tokens securely in database"""
    __tablename__ = 'password_reset_tokens'
    
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    token_hash = db.Column(db.String(256), nullable=False, unique=True)  # Store hash, not plain token
    created_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    expires_at = db.Column(db.DateTime, nullable=False)
    is_used = db.Column(db.Boolean, default=False)
    used_at = db.Column(db.DateTime, nullable=True)
    
    # Relationship to user
    user = db.relationship('User', backref='password_reset_tokens')
    
    def __init__(self, user_id, token_hash, expires_at):
        self.user_id = user_id
        self.token_hash = token_hash
        self.expires_at = expires_at
    
    def is_valid(self):
        """Check if token is valid (not used and not expired)"""
        from app.services.time_service import TimeService
        current_utc = TimeService.get_current_utc()
        
        # Ensure expires_at is timezone-aware for comparison
        if self.expires_at.tzinfo is None:
            # If timezone-naive, assume it's UTC (legacy data)
            expires_at_utc = self.expires_at.replace(tzinfo=current_utc.tzinfo)
        else:
            expires_at_utc = self.expires_at
        
        return not self.is_used and current_utc < expires_at_utc
    
    def mark_as_used(self):
        """Mark token as used"""
        self.is_used = True
        self.used_at = __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc()
        db.session.commit()
    
    @classmethod
    def cleanup_expired_tokens(cls):
        """Remove expired tokens from database"""
        from app.services.time_service import TimeService
        current_utc = TimeService.get_current_utc()
        
        # Normalize to naive datetime for database comparison (MySQL stores naive datetimes)
        current_utc_naive = TimeService.to_naive_utc(current_utc)
        
        expired_tokens = cls.query.filter(
            cls.expires_at < current_utc_naive
        ).all()
        
        for token in expired_tokens:
            db.session.delete(token)
        
        db.session.commit()
        return len(expired_tokens)
    
    @classmethod
    def invalidate_user_tokens(cls, user_id):
        """Invalidate all existing tokens for a user"""
        tokens = cls.query.filter_by(user_id=user_id, is_used=False).all()
        for token in tokens:
            token.mark_as_used()
        return len(tokens)
    
    def __repr__(self):
        return f'<PasswordResetToken {self.id} for User {self.user_id}>'

class SecurityAttempt(db.Model):
    """Security attempt tracking for database-based rate limiting"""
    __tablename__ = 'security_attempts'
    
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), nullable=False, index=True)
    attempt_type = db.Column(db.String(20), nullable=False)  # 'login', 'forgot_password'
    attempted_at = db.Column(db.DateTime, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc(), index=True)
    was_successful = db.Column(db.Boolean, default=False)
    attempt_count = db.Column(db.Integer, nullable=False)  # Track which attempt number this was
    # failure_reason column will be added via migration - commented out until migration runs
    # failure_reason = db.Column(db.String(50), nullable=True)  # 'rate_limit', 'recaptcha_failed', 'recaptcha_missing', 'invalid_credentials', 'rate_limit_cooldown', None (success)
    
    @classmethod
    def cleanup_old_attempts(cls, hours_to_keep=1):
        """
        Remove the failure histories that have ended: those of an email and attempt type whose newest failure is older
        than hours_to_keep (the inactivity that ends a history). A history still in progress is kept whole, so the
        cleanup never shortens it, whenever it runs. Removed users disappear from the blocked users panel.
        """
        from sqlalchemy import func
        from app.services.time_service import TimeService
        cutoff_date = TimeService.get_current_utc() - timedelta(hours=hours_to_keep)

        # Normalize to naive datetime for database comparison (MySQL stores naive datetimes)
        cutoff_date_naive = TimeService.to_naive_utc(cutoff_date)

        ended = db.session.query(cls.email, cls.attempt_type).group_by(cls.email, cls.attempt_type).having(
            func.max(cls.attempted_at) < cutoff_date_naive).all()
        removed = 0
        for email, attempt_type in ended:
            removed += cls.query.filter_by(email=email, attempt_type=attempt_type).delete()

        if removed:
            db.session.commit()
            print(f"Cleaned up {removed} expired security attempts (older than {hours_to_keep} hour(s))")

        return removed

    def __repr__(self):
        return f'<SecurityAttempt {self.email} - {self.attempt_type} - #{self.attempt_count}>'


class SecuritySettings(db.Model):
    """Model for storing runtime-configurable security settings"""
    __tablename__ = 'security_settings'
    
    id = db.Column(db.Integer, primary_key=True)
    setting_key = db.Column(db.String(100), unique=True, nullable=False, index=True)
    setting_value = db.Column(db.Text, nullable=True)
    setting_type = db.Column(db.String(20), nullable=False, server_default='string')  # string, int, float, bool, json
    description = db.Column(db.String(500), nullable=True)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: __import__('app.services.time_service', fromlist=['TimeService']).TimeService.get_current_utc())
    
    # Relationship to user
    updated_by_user = db.relationship('User', foreign_keys=[updated_by])
    
    @classmethod
    def get_setting(cls, key, default=None):
        """Get a setting value, converting to appropriate type"""
        try:
            # Check if table exists
            from sqlalchemy import inspect
            inspector = inspect(db.engine)
            if cls.__tablename__ not in inspector.get_table_names():
                return default
            
            setting = cls.query.filter_by(setting_key=key).first()
        except Exception:
            # Table doesn't exist yet or query failed, return default
            return default
        
        if not setting or setting.setting_value is None:
            return default
        
        value = setting.setting_value
        
        # Convert based on type
        if setting.setting_type == 'int':
            try:
                return int(value)
            except (ValueError, TypeError):
                return default
        elif setting.setting_type == 'float':
            try:
                return float(value)
            except (ValueError, TypeError):
                return default
        elif setting.setting_type == 'bool':
            return str(value).lower() in ('true', '1', 'yes', 'on')
        elif setting.setting_type == 'json':
            try:
                import json
                return json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return default
        else:  # string
            return value
    
    @classmethod
    def set_setting(cls, key, value, setting_type='string', updated_by=None, description=None):
        """Set a setting value, converting to string for storage"""
        from app.services.time_service import TimeService
        
        # Convert value to string based on type
        if setting_type == 'json':
            import json
            value_str = json.dumps(value)
        elif setting_type == 'bool':
            value_str = 'true' if value else 'false'
        else:
            value_str = str(value)
        
        setting = cls.query.filter_by(setting_key=key).first()
        if setting:
            setting.setting_value = value_str
            setting.setting_type = setting_type
            setting.updated_by = updated_by
            setting.updated_at = TimeService.get_current_utc()
            if description:
                setting.description = description
        else:
            setting = cls(
                setting_key=key,
                setting_value=value_str,
                setting_type=setting_type,
                updated_by=updated_by,
                description=description
            )
            db.session.add(setting)
        
        db.session.commit()
        return setting
    
    def __repr__(self):
        return f'<SecuritySettings {self.setting_key}={self.setting_value}>'


class APSchedulerJob(db.Model):
    """Model for APScheduler jobs table to ensure it's created with our custom last_run_time column."""
    
    __tablename__ = 'apscheduler_jobs'
    
    id = db.Column(db.String(191), primary_key=True)
    # Use double-precision float for Unix timestamps (single-precision float causes scheduler drift).
    next_run_time = db.Column(db.Float(precision=25), nullable=True)
    job_state = db.Column(db.LargeBinary, nullable=False)
    last_run_time = db.Column(db.DateTime, nullable=True)  # Our custom column for tracking execution history
    
    def __repr__(self):
        return f'<APSchedulerJob {self.id}>'