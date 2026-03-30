# app/__init__.py
import os
import importlib
from flask import Flask, redirect, url_for, request, jsonify, session
from datetime import datetime, timedelta
from flask_sqlalchemy import SQLAlchemy
from flask_session import Session
from flask_migrate import Migrate
from config import Config

# Create extensions outside create_app but don't initialize them
migrate = Migrate()

# Import extensions
from app.extensions import db, limiter, cache

def create_app(test_config=None):
    app = Flask(__name__, static_folder='static')
    
    # Simple middleware to trust X-Forwarded-Proto from nginx (for HTTPS URLs)
    # This is all we need - Flask will use this to set request.scheme correctly
    original_wsgi_app = app.wsgi_app
    def trust_proxy_scheme(environ, start_response):
        if 'HTTP_X_FORWARDED_PROTO' in environ:
            original_scheme = environ.get('wsgi.url_scheme', 'not set')
            new_scheme = environ['HTTP_X_FORWARDED_PROTO']
            environ['wsgi.url_scheme'] = new_scheme
            # Log when middleware modifies the scheme (only in development for debugging)
            if os.getenv('FLASK_DEBUG', '0') == '1':
                import logging
                logging.debug(f"ProxyFix: Changed scheme from {original_scheme} to {new_scheme} (from X-Forwarded-Proto)")
        return original_wsgi_app(environ, start_response)
    app.wsgi_app = trust_proxy_scheme
    
    # Add response_class for pytest-flask compatibility
    from flask import Response
    app.response_class = Response
    
    # Static file version for cache busting
    # Uses environment variable if set, otherwise uses app version
    # This should be set at build time (e.g., git commit hash, build timestamp)
    app.config['STATIC_FILE_VERSION'] = os.getenv('STATIC_FILE_VERSION', '1.0.0')
    
    # Make static file version available to templates
    @app.context_processor
    def inject_static_version():
        """Inject static file version and frontend debug flag into all templates"""
        return {
            'static_version': app.config['STATIC_FILE_VERSION'],
            'frontend_debug': app.config.get('DEBUG', False),
        }
    
    # Custom template filter for versioned static files
    @app.template_filter('static_versioned')
    def static_versioned(filename):
        """Add version query parameter to static file URLs for cache busting"""
        from flask import url_for
        version = app.config.get('STATIC_FILE_VERSION', '1.0.0')
        return url_for('static', filename=filename, v=version)
    
    if test_config is None:
        # Development: FLASK_DEBUG=1 or unset → Config (env/.env, no Parameter Store).
        # Production: FLASK_DEBUG=0 explicitly → ProductionConfig (AWS Parameter Store).
        # Default to development so local/flask run without env does not require AWS.
        is_production = os.getenv('FLASK_DEBUG') == '0'
        if is_production:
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
    
    # Register the self_evaluation blueprint
    from app.blueprints.self_evaluation import bp as self_evaluation_bp
    app.register_blueprint(self_evaluation_bp, url_prefix='/paciente-zero')
    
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
    
    # Cache management endpoints (simplified - no warming)
    # Cache warming removed - not needed for small app
    
    @app.route('/admin/cache/stats')
    def cache_stats():
        """
        Get cache performance statistics.
        Requires admin authentication.
        """
        if 'user_email' not in session:
            return jsonify({
                'success': False,
                'error': 'Authentication required',
                'timestamp': datetime.now().isoformat()
            }), 401
            
        from app.models import User
        user = User.query.filter_by(email=session['user_email']).first()
        
        if not user or not user.is_admin:
            return jsonify({
                'success': False,
                'error': 'Admin access required',
                'timestamp': datetime.now().isoformat()
            }), 403
        
        try:
            from app.services.cache_management_service import CacheManagementService
            cache_service = CacheManagementService()
            stats = cache_service.get_cache_stats()
            
            return jsonify({
                'success': True,
                'stats': stats,
                'timestamp': datetime.now().isoformat()
            }), 200
        except Exception as e:
            app.logger.error(f'Cache stats failed: {str(e)}')
            return jsonify({
                'success': False,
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
    
    # Register the compare blueprint
    from app.blueprints.compare import bp as compare_bp
    app.register_blueprint(compare_bp, url_prefix='/comparativo')
    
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
    from app.error_handlers import register_error_handlers, get_error_config
    register_error_handlers(app)

    # Error page routes: same template for all errors (used when nginx redirects 403/404/502/503 here)
    @app.route('/errors/<code>')
    def error_page(code):
        allowed = ('400', '403', '404', '429', '500', '502', '503')
        if code not in allowed:
            from flask import abort
            abort(404)
        config = get_error_config(code)
        from flask import render_template
        return render_template('errors/error.html', error_code=code, **config), int(code)

    # Add root route handler
    @app.route('/')
    def index():
        return redirect(url_for('auth.login'))

    # Debug route for integration tests: proxy middleware (X-Forwarded-Proto) verification
    if app.config.get('TESTING'):
        @app.route('/debug/proxy-scheme')
        def debug_proxy_scheme():
            from flask import request, jsonify
            proto = request.headers.get('X-Forwarded-Proto', 'not present')
            return jsonify({
                'request.scheme': request.scheme,
                'X-Forwarded-Proto header': proto,
                'wsgi.url_scheme (from environ)': request.environ.get('wsgi.url_scheme', 'not set'),
                'request.url': request.url,
                'request.url_root': request.url_root,
                'request.host_url': request.host_url,
                'url_for test (external)': url_for('auth.login', _external=True),
                'middleware_status': '✅ Working',
            })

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
        
        def is_shared_result_page():
            """Check if current page is a shared result page (for patients viewing results without login)."""
            endpoint = request.endpoint or ''
            return endpoint.startswith('shared_results')
            
        # Import TimeService for global template access
        from app.services.time_service import TimeService
            
        return dict(
            format_first_name=format_first_name,
            get_greeting=get_greeting,
            get_greeting_icon=get_greeting_icon,
            is_form_response_page=is_form_response_page,
            is_shared_result_page=is_shared_result_page,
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