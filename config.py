# config.py
from dotenv import load_dotenv
import os
from datetime import timedelta

# Load environment variables from .env file
load_dotenv()

class Config:
    # Flask secret key for session management
    SECRET_KEY = 'd7e017fdcafa4e7c9a111f9c7c8c4e70b9d12e5fc2825a209c5d76a588f685dc'  # Use the secure key we generated

    # API configuration (if needed)
    API_BASE_URL = os.getenv('API_BASE_URL', 'https://your-api-base-url')
    API_KEY = os.getenv('API_KEY')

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

    # Flask-Session configuration
    SESSION_TYPE = 'sqlalchemy'
    SESSION_SQLALCHEMY = None  # This will be set in create_app
    PERMANENT_SESSION_LIFETIME = timedelta(hours=24)  # Add this
    SESSION_PERMANENT = True  # Changed to True for persistent sessions
    SESSION_USE_SIGNER = True