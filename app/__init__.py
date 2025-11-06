# app/__init__.py
import os
import importlib
from flask import Flask, redirect, url_for, request, jsonify, session
from datetime import datetime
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
    
    # Add response_class for pytest-flask compatibility
    from flask import Response
    app.response_class = Response
    
    if test_config is None:
        # Use production config if FLASK_ENV is production, otherwise use development config
        if os.getenv('FLASK_ENV') == 'production':
            from config_prod import ProductionConfig
            app.config.from_object(ProductionConfig)
            ProductionConfig.init_app(app)
        else:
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
    
    # Health check endpoint for Docker and load balancers (internal only)
    @app.route('/health')
    def health_check():
        """Health check endpoint for monitoring"""
        try:
            # In test environment, just return healthy without database checks
            if app.config.get('TESTING', False):
                return jsonify({
                    'status': 'healthy',
                    'timestamp': datetime.now().isoformat(),
                    'version': '1.0.0',
                    'environment': 'testing'
                }), 200
            
            # Check database connection
            from sqlalchemy import text
            db.session.execute(text('SELECT 1'))
            
            # Check Redis connection (if configured)
            if app.config.get('CACHE_TYPE') == 'RedisCache':
                cache.get('health_check')
            
            return jsonify({
                'status': 'healthy',
                'timestamp': datetime.now().isoformat(),
                'version': '1.0.0'
            }), 200
        except Exception as e:
            app.logger.error(f'Health check failed: {str(e)}')
            return jsonify({
                'status': 'unhealthy',
                'error': str(e),
                'timestamp': datetime.now().isoformat()
            }), 503
    
    # Cache management endpoints for production deployment
    @app.route('/admin/cache/warm', methods=['POST'])
    def warm_cache():
        """
        Warm up application caches after deployment.
        Requires admin authentication OR valid deployment token.
        """
        # Check for deployment token (for automated deployments)
        deployment_token = request.headers.get('X-Deployment-Token')
        expected_token = os.getenv('DEPLOYMENT_TOKEN')
        
        # If deployment token is provided and valid, allow access
        if deployment_token and expected_token and deployment_token == expected_token:
            try:
                from app.services.cache_management_service import CacheManagementService
                cache_service = CacheManagementService()
                cache_service.warm_cache()
                
                return jsonify({
                    'status': 'success',
                    'message': 'Cache warming completed',
                    'timestamp': datetime.now().isoformat()
                }), 200
            except Exception as e:
                app.logger.error(f'Cache warming failed: {str(e)}')
                return jsonify({
                    'status': 'error',
                    'error': str(e),
                    'timestamp': datetime.now().isoformat()
                }), 500
        
        # Otherwise, require admin authentication
        if 'user_email' not in session:
            return jsonify({
                'status': 'error',
                'error': 'Authentication required',
                'timestamp': datetime.now().isoformat()
            }), 401
            
        from app.models import User
        user = User.query.filter_by(email=session['user_email']).first()
        
        if not user or not user.is_admin:
            return jsonify({
                'status': 'error',
                'error': 'Admin access required',
                'timestamp': datetime.now().isoformat()
            }), 403
        
        try:
            from app.services.cache_management_service import CacheManagementService
            cache_service = CacheManagementService()
            cache_service.warm_cache()
            
            return jsonify({
                'status': 'success',
                'message': 'Cache warming completed',
                'timestamp': datetime.now().isoformat()
            }), 200
        except Exception as e:
            app.logger.error(f'Cache warming failed: {str(e)}')
            return jsonify({
                'status': 'error',
                'error': str(e),
                'timestamp': datetime.now().isoformat()
            }), 500
    
    @app.route('/admin/cache/stats')
    def cache_stats():
        """
        Get cache performance statistics.
        Requires admin authentication.
        """
        if 'user_email' not in session:
            return jsonify({
                'status': 'error',
                'error': 'Authentication required',
                'timestamp': datetime.now().isoformat()
            }), 401
            
        from app.models import User
        user = User.query.filter_by(email=session['user_email']).first()
        
        if not user or not user.is_admin:
            return jsonify({
                'status': 'error',
                'error': 'Admin access required',
                'timestamp': datetime.now().isoformat()
            }), 403
        
        try:
            from app.services.cache_management_service import CacheManagementService
            cache_service = CacheManagementService()
            stats = cache_service.get_cache_stats()
            
            return jsonify({
                'status': 'success',
                'stats': stats,
                'timestamp': datetime.now().isoformat()
            }), 200
        except Exception as e:
            app.logger.error(f'Cache stats failed: {str(e)}')
            return jsonify({
                'status': 'error',
                'error': str(e),
                'timestamp': datetime.now().isoformat()
            }), 500
    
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
        from flask import request
        
        def format_first_name(full_name):
            if not full_name:
                return "Usuário"
            first_name = full_name.split()[0]
            return first_name[0].upper() + first_name[1:].lower() if first_name else "Usuário"
        
        def get_greeting():
            """Get time-appropriate greeting with user name."""
            try:
                from app.services.greeting_service import GreetingService
                user_name = session.get('full_name', '') if session else ''
                return GreetingService.get_cached_greeting(user_name)
            except Exception:
                # Fallback to simple greeting if service fails
                return "Olá, Usuário!"
        
        def get_greeting_icon():
            """Get time-appropriate icon information."""
            from app.services.greeting_service import GreetingService
            return GreetingService.get_cached_icon()
        
        def is_form_response_page():
            """Check if current page is a form response page (intro, question, or completion)."""
            endpoint = request.endpoint or ''
            return (endpoint.startswith('form') and 
                    any(x in endpoint for x in ['.intro', '.question', '.show_completion']))
            
        # Import TimeService for global template access
        from app.services.time_service import TimeService
            
        return dict(
            format_first_name=format_first_name,
            get_greeting=get_greeting,
            get_greeting_icon=get_greeting_icon,
            is_form_response_page=is_form_response_page,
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