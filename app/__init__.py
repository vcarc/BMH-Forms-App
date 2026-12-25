# app/__init__.py
import os
import importlib
import secrets
from flask import Flask, g, redirect, url_for, request, jsonify, session
from datetime import datetime
from flask_session import Session
from flask_migrate import Migrate
from config import configure_app
from werkzeug.middleware.proxy_fix import ProxyFix

# Create extensions outside create_app but don't initialize them
migrate = Migrate()

# Import extensions
from app.extensions import db, limiter, cache, csrf

# Scripts run from the application's own files and, inside a page, only with the nonce of that response. reCAPTCHA needs the Google addresses.
CONTENT_SECURITY_POLICY = '; '.join((
    "default-src 'self'",
    "script-src 'self' 'nonce-{nonce}' https://www.google.com/recaptcha/ https://www.gstatic.com/recaptcha/",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "connect-src 'self' https://www.google.com/recaptcha/",
    "frame-src https://www.google.com/recaptcha/ https://recaptcha.google.com/recaptcha/",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'self'",
))
# Pages with a person's results that did not already forbid the browser to keep a copy.
NOT_STORED_BY_BROWSERS = frozenset({
    'results.view_result', 'shared_results.view_shared_result', 'shared_results.shared_result', 'compare.view_compare',
    'admin.get_patients_data', 'admin.get_patients_data_table',
})


def csp_nonce():
    """The value that lets this response's own inline scripts run."""
    if 'csp_nonce' not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce

def create_app(test_config=None):
    app = Flask(__name__, static_folder='static')
    
    # Exactly one public nginx proxy; nginx overwrites forwarding headers.
    # Keep the application port private: these headers are trusted only at that boundary.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1,
                             x_host=0, x_port=0, x_prefix=0)

    # Add response_class for pytest-flask compatibility
    from flask import Response
    app.response_class = Response
    
    # Release identifier for cache busting and the X-BMH-Release header.
    # Production images bake it in at build time (Dockerfile prod target, BMH_VERSION).
    app.config['STATIC_FILE_VERSION'] = os.getenv('STATIC_FILE_VERSION') or '1.0.0'
    
    # Make static file version available to templates
    @app.context_processor
    def inject_static_version():
        """Inject static file version and frontend debug flag into all templates"""
        return {
            'static_version': app.config['STATIC_FILE_VERSION'],
            'frontend_debug': app.config.get('DEBUG', False),
            'csp_nonce': csp_nonce,
        }
    
    # Custom template filter for versioned static files
    @app.template_filter('static_versioned')
    def static_versioned(filename):
        """Release builds serve static files from a versioned folder; development uses the plain path, so every module has one URL."""
        from flask import url_for
        version = app.config.get('STATIC_FILE_VERSION', '1.0.0')
        if os.getenv('BMH_VERSIONED_ASSETS') == 'true':
            return url_for('static', filename=f'releases/{version}/{filename}')
        return url_for('static', filename=filename)

    # Direct container requests serve only this image. Public release assets are
    # served by nginx from retained current/previous snapshots.
    @app.route('/static/releases/<release>/<path:filename>')
    @limiter.exempt
    def release_static(release, filename):
        from flask import abort, send_from_directory
        if release != app.config['STATIC_FILE_VERSION']:
            abort(404)
        response = send_from_directory(app.static_folder, filename, max_age=31536000)
        response.cache_control.public = True
        response.cache_control.immutable = True
        return response

    @app.after_request
    def add_release_header(response):
        response.headers['X-BMH-Release'] = app.config['STATIC_FILE_VERSION']
        return response

    @app.after_request
    def add_page_security_headers(response):
        if response.mimetype == 'text/html':
            response.headers['Content-Security-Policy'] = CONTENT_SECURITY_POLICY.format(nonce=csp_nonce())
        if request.endpoint in NOT_STORED_BY_BROWSERS:
            response.headers['Cache-Control'] = 'private, no-store'
        return response

    configure_app(app, overrides=test_config)

    # Setup comprehensive logging first
    from app.logging_config import setup_logging
    setup_logging(app)
    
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
    from app.session_security import StoredSessionInterface, end_login_of_changed_account
    app.session_interface.__class__ = StoredSessionInterface  # built by Flask-Session from its own settings
    app.before_request(end_login_of_changed_account)
    limiter.init_app(app)
    csrf.init_app(app)
    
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
    @limiter.exempt
    def health_check():
        """Health check endpoint for monitoring"""
        payload = {
            'status': 'healthy',
            'timestamp': datetime.now().isoformat(),
            'version': app.config['STATIC_FILE_VERSION'],
        }
        try:
            # In test environment, just return healthy without database checks
            if app.config.get('TESTING', False):
                payload['environment'] = 'testing'
                return jsonify(payload), 200
            
            # Check database connection
            from sqlalchemy import text
            db.session.execute(text('SELECT 1'))
            
            # Check Redis connection (if configured)
            if app.config.get('CACHE_TYPE') == 'RedisCache':
                cache.get('health_check')

            # Login reads these settings on every attempt: one that cannot be read is not ready for traffic.
            from app.services.auth_helpers import RATE_LIMIT_CONFIGS, load_rate_limit_config
            for attempt_type in RATE_LIMIT_CONFIGS:
                if load_rate_limit_config(attempt_type)[1]:
                    raise RuntimeError(f'Stored {attempt_type} rate limit settings cannot be read')

            return jsonify(payload), 200
        except Exception as e:
            app.logger.error(f'Health check failed: {str(e)}')
            # The reason stays in the log: exception text can name hosts or SQL.
            return jsonify({
                'status': 'unhealthy',
                'timestamp': datetime.now().isoformat()
            }), 503
    
    @app.route('/api/timezone', methods=['POST'])
    def set_timezone():
        """Set user timezone preference: an IANA name and/or the UTC offset in minutes, as the browser reports them."""
        import re
        import pytz
        data = request.get_json(silent=True)
        invalid = (jsonify({'success': False, 'error': 'Fuso horário inválido.'}), 400)
        if not isinstance(data, dict):
            return invalid
        timezone_name, offset = data.get('timezone'), data.get('offset')
        # Real offsets run from UTC-12:00 to UTC+14:00 and include half- and quarter-hour zones.
        if offset is not None and not (type(offset) is int and -720 <= offset <= 840):
            return invalid
        if timezone_name is not None:
            if not (isinstance(timezone_name, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}', timezone_name)
                    and len(timezone_name) <= 64):
                return invalid                      # not even shaped like a zone name: garbage, refused
            if timezone_name not in pytz.all_timezones_set:
                # A well-formed name this server's tz database does not know (a browser newer than the server): the zone
                # is not stored, but the offset the same browser reports still is, and a stored valid zone is kept.
                if offset is None:
                    return invalid
                timezone_name = None
        if timezone_name is not None:
            session['user_timezone'] = timezone_name
        if offset is not None:
            session['user_timezone_offset'] = offset
        return jsonify({'success': True})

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

    # Error page routes: same template for all errors (used when nginx sends 403 here; dev nginx also redirects 502/503)
    @app.route('/errors/<code>')
    @limiter.exempt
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
        from app.services.greeting_service import GreetingService
        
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
            format_first_name=GreetingService.format_first_name,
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