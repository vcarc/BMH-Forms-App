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

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

# Create extensions outside create_app but don't initialize them
db = SQLAlchemy()
migrate = Migrate()

def create_app():
    app = Flask(__name__, static_folder='../static')
    
    # Load config
    app.config.from_object(Config)
    
    # Check for required email configuration
    if not app.config.get('MAIL_USERNAME') or not app.config.get('MAIL_PASSWORD'):
        logging.warning("Email credentials are missing. Password reset and account verification may not work properly.")
    
    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    
    # Session configuration
    app.config['SESSION_SQLALCHEMY'] = db
    Session(app)
    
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