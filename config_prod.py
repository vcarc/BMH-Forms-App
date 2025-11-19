# Production Configuration for BMH Forms App
# Uses AWS Systems Manager Parameter Store for secrets
import os
import json
from datetime import timedelta
import boto3
from botocore.exceptions import ClientError

class ProductionConfig:
    """Production configuration class with AWS Parameter Store integration"""
    
    # Cache for parameters to avoid repeated AWS API calls
    _parameter_cache = {}
    
    @staticmethod
    def get_parameter(parameter_name, decrypt=True, default=None):
        """
        Fetch parameter from AWS Parameter Store with caching
        
        Args:
            parameter_name: Name of the parameter (e.g., '/bmh/prod/secret-key')
            decrypt: Whether to decrypt SecureString parameters
            default: Default value if parameter not found
        
        Returns:
            Parameter value or default
        """
        # Check cache first
        if parameter_name in ProductionConfig._parameter_cache:
            return ProductionConfig._parameter_cache[parameter_name]
        
        try:
            # Use AWS credentials from environment if provided (passed from host via load_secrets.sh)
            # Otherwise boto3 will use default credential chain (IAM role, etc.)
            aws_access_key_id = os.getenv('AWS_ACCESS_KEY_ID')
            aws_secret_access_key = os.getenv('AWS_SECRET_ACCESS_KEY')
            
            # Build client with credentials if provided, otherwise use default chain
            client_kwargs = {
                'region_name': os.getenv('AWS_REGION', 'sa-east-1')
            }
            if aws_access_key_id and aws_secret_access_key:
                client_kwargs['aws_access_key_id'] = aws_access_key_id
                client_kwargs['aws_secret_access_key'] = aws_secret_access_key
            
            ssm_client = boto3.client('ssm', **client_kwargs)
            response = ssm_client.get_parameter(
                Name=parameter_name,
                WithDecryption=decrypt
            )
            value = response['Parameter']['Value']
            
            # Cache the value
            ProductionConfig._parameter_cache[parameter_name] = value
            return value
            
        except ClientError as e:
            error_code = e.response['Error']['Code']
            if error_code == 'ParameterNotFound':
                if default is not None:
                    print(f"Warning: Parameter {parameter_name} not found, using default")
                    return default
                raise ValueError(f"Required parameter {parameter_name} not found in Parameter Store")
            else:
                raise Exception(f"Error fetching parameter {parameter_name}: {e}")
        except Exception as e:
            raise Exception(f"Unexpected error fetching parameter {parameter_name}: {e}")
    
    # Security Settings
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600  # 1 hour
    # Only require HTTPS cookies when SSL is configured
    USE_HTTPS = os.getenv('USE_HTTPS', 'false').lower() == 'true'
    SESSION_COOKIE_SECURE = USE_HTTPS  # HTTPS only when SSL configured
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)  # Shorter session in production
    
    # reCAPTCHA v3 configuration
    RECAPTCHA_VERIFY_URL = 'https://www.google.com/recaptcha/api/siteverify'
    RECAPTCHA_MINIMUM_SCORE = 0.6  # Higher threshold for production
    
    # AWS Configuration (for SES)
    AWS_REGION = os.getenv('AWS_REGION', 'sa-east-1')  # Can stay in env var (not sensitive)
    
    # Email configuration for AWS SES
    MAIL_PORT = 587  # Can be hardcoded (not sensitive)
    MAIL_USE_TLS = True
    MAIL_USE_SSL = False
    
    # Database configuration
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_recycle': 300,
        'pool_size': 20,
        'max_overflow': 30,
        'pool_timeout': 20,
        'connect_args': {
            'charset': 'utf8mb4',
            'autocommit': True
        }
    }
    
    # Flask-Session configuration - Use database for persistence and scalability
    SESSION_TYPE = 'sqlalchemy'
    SESSION_SQLALCHEMY = None  # Will be set to the app's db instance in create_app
    SESSION_PERMANENT = True
    SESSION_USE_SIGNER = True
    SESSION_SQLALCHEMY_TABLE = 'flask_sessions'
    
    # Flask-Caching configuration
    CACHE_TYPE = 'RedisCache'
    CACHE_DEFAULT_TIMEOUT = 600  # 10 minutes default for production
    CACHE_KEY_PREFIX = 'bmh_prod_cache:'
    
    # Cache timeouts for different data types (longer in production)
    CACHE_TIMEOUT_DATABASE_MANAGER = 300  # 5 minutes for user/member data
    CACHE_TIMEOUT_PATIENTS = 120  # 2 minutes for patient data
    CACHE_TIMEOUT_FORM_RESULTS = 60  # 1 minute for form results
    
    # Form link expiration - how long patient links remain valid
    FORM_LINK_EXPIRATION_HOURS = 168  # 7 days (changed from 24 hours)
    
    # Rate Limiting (stricter in production)
    RATELIMIT_DEFAULT = "1000 per hour"
    RATELIMIT_HEADERS_ENABLED = True
    
    # Logging Configuration
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    LOG_MAX_BYTES = int(os.getenv('LOG_MAX_BYTES', '10485760'))  # 10MB
    LOG_BACKUP_COUNT = int(os.getenv('LOG_BACKUP_COUNT', '10'))
    
    # Scheduler Configuration
    SCHEDULER_API_ENABLED = os.getenv('SCHEDULER_API_ENABLED', 'false').lower() == 'true'
    SCHEDULER_TIMEZONE = os.getenv('SCHEDULER_TIMEZONE', 'America/Sao_Paulo')
    
    # Production-specific settings
    DEBUG = False
    TESTING = False
    
    @staticmethod
    def init_app(app):
        """Initialize application with production settings"""
        # Load secrets from AWS Parameter Store
        # AWS credentials (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY) should be
        # passed as environment variables from the host (fetched via load_secrets.sh)
        try:
            # Flask Configuration
            app.config['SECRET_KEY'] = ProductionConfig.get_parameter('/bmh/prod/secret-key')
            
            # reCAPTCHA v3 configuration
            app.config['RECAPTCHA_SITE_KEY'] = ProductionConfig.get_parameter('/bmh/prod/recaptcha-site-key', decrypt=False)
            app.config['RECAPTCHA_SECRET_KEY'] = ProductionConfig.get_parameter('/bmh/prod/recaptcha-secret-key')
            
            # AWS Configuration (for SES)
            app.config['AWS_ACCESS_KEY'] = ProductionConfig.get_parameter('/bmh/prod/aws-access-key')
            app.config['AWS_SECRET_KEY'] = ProductionConfig.get_parameter('/bmh/prod/aws-secret-key')
            
            # Email configuration for AWS SES
            app.config['MAIL_SERVER'] = ProductionConfig.get_parameter('/bmh/prod/mail-server', decrypt=False, default='email-smtp.sa-east-1.amazonaws.com')
            app.config['MAIL_USERNAME'] = ProductionConfig.get_parameter('/bmh/prod/mail-username')
            app.config['MAIL_PASSWORD'] = ProductionConfig.get_parameter('/bmh/prod/mail-password')
            app.config['MAIL_DEFAULT_SENDER'] = ProductionConfig.get_parameter('/bmh/prod/mail-sender', decrypt=False)
            
            # Database configuration
            db_user = ProductionConfig.get_parameter('/bmh/prod/db-user', decrypt=False, default='bmh_user')
            db_password = ProductionConfig.get_parameter('/bmh/prod/db-password')
            app.config['DB_USER'] = db_user
            app.config['DB_PASSWORD'] = db_password
            app.config['DB_ROOT_PASSWORD'] = ProductionConfig.get_parameter('/bmh/prod/db-root-password')
            app.config['SQLALCHEMY_DATABASE_URI'] = f"mysql+pymysql://{db_user}:{db_password}@db:3306/bmh_db"
            
            # Redis configuration
            redis_password = ProductionConfig.get_parameter('/bmh/prod/redis-password')
            app.config['REDIS_PASSWORD'] = redis_password
            app.config['CACHE_REDIS_URL'] = f"redis://:{redis_password}@redis:6379/0"
            app.config['RATELIMIT_STORAGE_URL'] = f"redis://:{redis_password}@redis:6379/1"
            
        except Exception as e:
            raise Exception(f"Failed to load production configuration from Parameter Store: {e}")
        
        # Configure rate limiter to use Redis in production
        from app.extensions import limiter
        limiter.storage_uri = app.config.get('RATELIMIT_STORAGE_URL', 'redis://redis:6379/1')
        
        # Additional production-specific initialization can go here
        pass
