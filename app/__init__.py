# app/__init__.py
import os
import importlib
from flask import Flask, redirect, url_for, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_session import Session
from flask_migrate import Migrate
from datetime import timedelta
from config import Config

# Create extensions outside create_app but don't initialize them
migrate = Migrate()

# Import extensions
from app.extensions import db, limiter, cache

def create_app(test_config=None):
    app = Flask(__name__, static_folder='static')
    
    if test_config is None:
        # Use the Config class instead of manual config loading
        app.config.from_object(Config)
    else:
        app.config.update(test_config)
    
    # Setup comprehensive logging first
    from app.logging_config import setup_logging
    loggers = setup_logging(app)
    
    # Check for required email configuration
    if not all(key in app.config for key in ['MAIL_SERVER', 'MAIL_PORT', 'MAIL_USERNAME', 'MAIL_PASSWORD']):
        app.logger.warning('Email configuration is incomplete. Email functionality will be disabled.')
    
    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    cache.init_app(app)
    
    # Configure session to use our existing db instance
    app.config['SESSION_SQLALCHEMY'] = db
    
    # Import and initialize login_manager from models after db is initialized
    from app.models import login_manager
    login_manager.init_app(app)
    
    Session(app)
    limiter.init_app(app)
    
    # Initialize scheduler (after all extensions are initialized)
    from app.tasks import init_scheduler
    init_scheduler(app)
    
    # Set up login manager
    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Por favor, faça login para acessar esta página.'
    login_manager.login_message_category = 'info'
    
    # Register the auth blueprint
    from app.blueprints.auth import bp as auth_bp
    app.register_blueprint(auth_bp)
    
    # Register the home blueprint
    from app.blueprints.home import bp as home_bp
    app.register_blueprint(home_bp, url_prefix='/home')
    
    # Register the legal blueprint (no URL prefix for clean URLs)
    from app.blueprints.legal import bp as legal_bp
    app.register_blueprint(legal_bp)
    
    # Register the dashboard blueprint
    from app.blueprints.dashboard import bp as dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix='/dashboard')
    
    # Register the forms_management blueprint
    from app.blueprints.forms_management import bp as forms_management_bp
    app.register_blueprint(forms_management_bp, url_prefix='/avaliacoes')
    
    # Register the admin blueprint
    from app.blueprints.admin import bp as admin_bp
    app.register_blueprint(admin_bp, url_prefix='/admin')
    
    # Add timezone API route
    @app.route('/api/timezone', methods=['POST'])
    def set_timezone():
        """Set user timezone preference"""
        try:
            from app.services.time_service import TimeService
            data = request.get_json()
            timezone_name = data.get('timezone')
            offset = data.get('offset')
            
            # Store both timezone name and offset
            if timezone_name:
                session['user_timezone'] = timezone_name
            if offset is not None:
                session['user_timezone_offset'] = offset
                
            return jsonify({'success': True})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)})
    
    # Register the results blueprint
    from app.blueprints.results import bp as results_bp
    app.register_blueprint(results_bp, url_prefix='/resultados')
    
    # Register the shared_results blueprint
    from app.blueprints.shared_results import bp as shared_results_bp
    app.register_blueprint(shared_results_bp)
    
    # Dynamically load form directories
    form_modules = []
    forms_dir = os.path.join(os.path.dirname(__file__), 'blueprints', 'forms')
    
    if os.path.exists(forms_dir):
        for form_name in os.listdir(forms_dir):
            form_path = os.path.join(forms_dir, form_name)
            
            if os.path.isdir(form_path) and os.path.exists(os.path.join(form_path, 'questions.py')):
                try:
                    questions_module = importlib.import_module(f'app.blueprints.forms.{form_name}.questions')
                    form_modules.append((form_name, questions_module))
                    app.logger.debug(f"Successfully imported questions module for {form_name}")
                except ImportError as e:
                    app.logger.warning(f"Failed to import questions module for {form_name}: {e}")

        from app.blueprints.forms.routes import create_form_blueprint
        for form_name, questions_module in form_modules:
            try:
                app.register_blueprint(create_form_blueprint(form_name, questions_module))
                app.logger.info(f"Successfully registered form blueprint: {form_name}")
            except Exception as e:
                app.logger.error(f"Failed to register blueprint for {form_name}: {e}")

    # Register CLI commands - move this to the end to avoid circular imports
    from app.commands import register_commands
    register_commands(app)

    # Register error handlers
    from app.error_handlers import register_error_handlers
    register_error_handlers(app)

    # Add root route handler
    @app.route('/')
    def index():
        return redirect(url_for('auth.login'))

    # Add custom template context processors
    @app.context_processor
    def utility_processor():
        def format_first_name(full_name):
            if not full_name:
                return "Usuário"
            first_name = full_name.split()[0]
            return first_name[0].upper() + first_name[1:].lower() if first_name else "Usuário"
            
        # Import TimeService for global template access
        from app.services.time_service import TimeService
            
        return dict(
            format_first_name=format_first_name,
            time_service=TimeService
        )
    
    # Create all database tables
    with app.app_context():
        # When using migrations, we don't call db.create_all()
        # db.create_all()
        pass
        
    # No longer using automatic data import
    # CVS members can be managed through the web interface
    
    app.logger.info("BMH Application initialized successfully - Ready to serve requests")
    return app