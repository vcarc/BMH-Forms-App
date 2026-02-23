# config.py
from dotenv import load_dotenv
import os
from datetime import timedelta

# Load environment variables from .env file
load_dotenv()

class Config:
    # Flask secret key for session management - NEVER hardcode in production!
    SECRET_KEY = os.environ.get('SECRET_KEY') or os.urandom(32).hex()

    # Frontend debug logging: only True when FLASK_DEBUG=1 or FLASK_ENV=development (no console spam in production)
    DEBUG = os.getenv('FLASK_DEBUG', '0') == '1' or os.getenv('FLASK_ENV', '') == 'development'

    # reCAPTCHA v3 configuration
    # Site key is public and can be hardcoded or in env
    RECAPTCHA_SITE_KEY = os.getenv('RECAPTCHA_SITE_KEY')
    # Secret key MUST be in environment variables (never commit to code)
    RECAPTCHA_SECRET_KEY = os.getenv('RECAPTCHA_SECRET_KEY')
    RECAPTCHA_VERIFY_URL = 'https://www.google.com/recaptcha/api/siteverify'
    RECAPTCHA_MINIMUM_SCORE = float(os.getenv('RECAPTCHA_MINIMUM_SCORE', '0.5'))

    # AWS configuration (if needed)
    AWS_ACCESS_KEY = os.getenv('AWS_ACCESS_KEY')
    AWS_SECRET_KEY = os.getenv('AWS_SECRET_KEY')
    AWS_REGION = os.getenv('AWS_REGION', 'sa-east-1')  # Updated to South America (São Paulo)

    # Email configuration for AWS SES
    MAIL_SERVER = os.getenv('MAIL_SERVER')  # AWS SES SMTP endpoint
    MAIL_PORT = int(os.getenv('MAIL_PORT', 587))
    MAIL_USE_TLS = os.getenv('MAIL_USE_TLS', 'True').lower() in ('true', 'yes', '1')
    MAIL_USE_SSL = False  # Add this back, but keep it False since we use TLS with AWS SES
    MAIL_USERNAME = os.getenv('MAIL_USERNAME')  # AWS SES SMTP username
    MAIL_PASSWORD = os.getenv('MAIL_PASSWORD')  # AWS SES SMTP password
    MAIL_DEFAULT_SENDER = os.getenv('MAIL_DEFAULT_SENDER')

    # Remove unnecessary settings
    # MAIL_USE_SSL = os.getenv('MAIL_USE_SSL', 'False').lower() in ('true', 'yes', '1')  # Not needed for AWS SES

    # Database configuration
    DB_ROOT_PASSWORD = os.environ.get('DB_ROOT_PASSWORD')
    DB_USER = os.environ.get('DB_USER')
    DB_PASSWORD = os.environ.get('DB_PASSWORD')
    SQLALCHEMY_DATABASE_URI = os.environ.get('SQLALCHEMY_DATABASE_URI')
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Flask-Session configuration - Use database for persistence and scalability
    SESSION_TYPE = 'sqlalchemy'
    SESSION_SQLALCHEMY = None  # Will be set to the app's db instance in create_app
    SESSION_PERMANENT = True
    SESSION_USE_SIGNER = True
    PERMANENT_SESSION_LIFETIME = timedelta(hours=24)
    SESSION_SQLALCHEMY_TABLE = 'flask_sessions'  # Custom table name
    
    # Flask-Caching configuration
    # Use Redis in development for production parity
    CACHE_TYPE = 'RedisCache'
    CACHE_REDIS_URL = os.getenv('REDIS_URL', 'redis://redis:6379/0')  # Use 'redis' hostname in Docker
    CACHE_DEFAULT_TIMEOUT = 300  # 5 minutes default
    CACHE_KEY_PREFIX = 'bmh_dev_cache:'
    
    # Cache timeouts for different data types
    CACHE_TIMEOUT_DATABASE_MANAGER = 180  # 3 minutes for user/member data
    CACHE_TIMEOUT_PATIENTS = 60  # 1 minute for patient data
    CACHE_TIMEOUT_FORM_RESULTS = 30  # 30 seconds for form results
    
    # Form link expiration - how long patient links remain valid
    FORM_LINK_EXPIRATION_HOURS = 168  # 7 days (changed from 24 hours)
    
    # Rate Limiting Defaults (can be overridden in database via SecuritySettings)
    DEFAULT_RATE_LIMIT_CONFIGS = {
        'login': {
            'free_attempts': 4,  # First 4 attempts have no delays
            'delay_schedule': {5: 1, 6: 3, 7: 10},  # Delays start at attempt 5: 1min, 3min, 10min
            'captcha_threshold': 5,  # CAPTCHA starting at attempt 5
            'session_key': 'login_attempts'
        },
        'forgot_password': {
            'free_attempts': 0,  # No free attempts
            'delay_schedule': {1: 1, 2: 3, 3: 10},  # Delays start immediately: 1min, 3min, 10min  
            'captcha_threshold': 2,  # CAPTCHA starting at attempt 2
            'session_key': 'reset_attempts'
        }
    }
    
    # Password Policy Defaults (can be overridden in database via SecuritySettings)
    DEFAULT_PASSWORD_POLICY = {
        'min_length': 8,
        'max_length': 128,
        'requires_uppercase': True,
        'requires_lowercase': True,
        'requires_number': True,
        'requires_special': True
    }