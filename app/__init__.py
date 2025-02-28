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

    # Create all database tables
    with app.app_context():
        # When using migrations, we don't call db.create_all()
        # db.create_all()
        pass
        
    # No longer using automatic data import
    # CVS members can be managed through the web interface
    
    logging.info("Application initialized successfully")
    return app