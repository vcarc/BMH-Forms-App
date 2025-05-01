# app/__init__.py
import os
import importlib
import logging
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_session import Session
from flask_migrate import Migrate
from datetime import timedelta
from config import Config
from flask_login import LoginManager

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create extensions outside create_app but don't initialize them
db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()

# Import limiter instance from extensions module
from app.extensions import limiter

def create_app(test_config=None):
    app = Flask(__name__, static_folder='static')
    
    if test_config is None:
        # Load config from environment variables
        app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev')
        app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'mysql+pymysql://bmh-db:4a4xtSyjODgOTt@db/bmh_db')
        app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
        
        # Email configuration
        app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER')
        app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
        app.config['MAIL_USE_TLS'] = os.environ.get('MAIL_USE_TLS', 'true').lower() == 'true'
        app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME')
        app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD')
        app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER')
        
        # Session configuration
        app.config['SESSION_TYPE'] = 'filesystem'
    else:
        app.config.update(test_config)
    
    # Check for required email configuration
    if not all(key in app.config for key in ['MAIL_SERVER', 'MAIL_PORT', 'MAIL_USERNAME', 'MAIL_PASSWORD']):
        logger.warning('Email configuration is incomplete. Email functionality will be disabled.')
    
    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    Session(app)
    limiter.init_app(app)
    
    # Set up login manager
    login_manager.login_view = 'main.login'
    login_manager.login_message = 'Por favor, faça login para acessar esta página.'
    login_manager.login_message_category = 'info'
    
    # Register the main blueprint
    from app.routes import main
    app.register_blueprint(main)
    
    # Dynamically load form directories
    form_modules = []
    forms_dir = os.path.join(os.path.dirname(__file__), 'forms')
    
    if os.path.exists(forms_dir):
        for form_name in os.listdir(forms_dir):
            form_path = os.path.join(forms_dir, form_name)
            
            if os.path.isdir(form_path) and os.path.exists(os.path.join(form_path, 'questions.py')):
                try:
                    questions_module = importlib.import_module(f'app.forms.{form_name}.questions')
                    form_modules.append((form_name, questions_module))
                except ImportError as e:
                    print(f"Failed to import questions module for {form_name}: {e}")

        from app.forms.routes import create_form_blueprint
        for form_name, questions_module in form_modules:
            try:
                app.register_blueprint(create_form_blueprint(form_name, questions_module))
            except Exception as e:
                print(f"Failed to register blueprint for {form_name}: {e}")

    # Register CLI commands - move this to the end to avoid circular imports
    from app.commands import register_commands
    register_commands(app)

    # Add custom template context processors
    @app.context_processor
    def utility_processor():
        def get_greeting(name):
            import datetime
            hour = datetime.datetime.now().hour
            if hour >= 6 and hour < 12:
                return f"Bom dia, {name}!"
            elif hour >= 12 and hour < 18:
                return f"Boa tarde, {name}!"
            else:
                return f"Boa noite, {name}!"
        
        def format_first_name(full_name):
            if not full_name:
                return "Usuário"
            first_name = full_name.split()[0]
            return first_name[0].upper() + first_name[1:].lower() if first_name else "Usuário"
            
        return dict(
            get_greeting=get_greeting,
            format_first_name=format_first_name
        )
    
    # Create all database tables
    with app.app_context():
        # When using migrations, we don't call db.create_all()
        # db.create_all()
        pass
        
    # No longer using automatic data import
    # CVS members can be managed through the web interface
    
    logging.info("Application initialized successfully")
    return app