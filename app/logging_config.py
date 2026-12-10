import logging
import os
import traceback
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from flask import has_request_context, request, g
import sys
import time

from log_redaction import redact_target

# Returned in place of an exception's text by operations whose other errors are specific, useful messages.
UNEXPECTED_ERROR = 'Não foi possível concluir a operação. Tente novamente.'


def describe_error(error):
    """An exception for the logs without its message, which can quote SQL values: type, database error code and stack."""
    original = getattr(error, 'orig', None)
    codes = (('database error', original.args[0] if original is not None and original.args else None),
             ('SMTP', getattr(error, 'smtp_code', None)), ('errno', getattr(error, 'errno', None)))
    category = type(error).__name__ + ''.join(f' ({name} {code})' for name, code in codes if isinstance(code, int))
    return category + '\n' + ''.join(traceback.format_tb(error.__traceback__))

def setup_logging(app):
    """
    Set up comprehensive logging for the application
    """
    log_to_files = os.getenv("LOG_TO_FILES", "").strip().lower() in {"1", "true", "yes", "on"}
    
    # Determine log level based on environment
    if app.debug or app.testing:
        log_level = logging.DEBUG
        console_level = logging.INFO
    else:
        log_level = logging.INFO
        console_level = logging.INFO
    
    # Create formatters
    detailed_formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)s in %(module)s.%(funcName)s (%(filename)s:%(lineno)d): %(message)s'
    )
    
    simple_formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    # Remove existing handlers to avoid duplicates
    app.logger.handlers.clear()
    
    # Set the base log level
    app.logger.setLevel(log_level)
    
    # Console handler (recommended for production in containers)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(console_level)
    console_handler.setFormatter(simple_formatter)
    app.logger.addHandler(console_handler)
    
    access_logger = logging.getLogger('bmh.access')
    access_logger.setLevel(logging.INFO)
    access_logger.propagate = False  # Don't propagate to root logger
    
    security_logger = logging.getLogger('bmh.security')
    security_logger.setLevel(logging.WARNING)
    security_logger.propagate = False
    
    business_logger = logging.getLogger('bmh.business')
    business_logger.setLevel(logging.INFO)
    business_logger.propagate = False

    # Default: keep access/security/business logs on stdout too (container-friendly).
    # If you explicitly want file logs (e.g., bare-metal without log aggregation), set LOG_TO_FILES=1.
    if log_to_files:
        if not os.path.exists('logs'):
            os.mkdir('logs')

        file_handler = RotatingFileHandler(
            'logs/bmh_app.log',
            maxBytes=10 * 1024 * 1024,  # 10MB
            backupCount=10
        )
        file_handler.setLevel(log_level)
        file_handler.setFormatter(detailed_formatter)
        app.logger.addHandler(file_handler)

        error_handler = RotatingFileHandler(
            'logs/bmh_errors.log',
            maxBytes=5 * 1024 * 1024,  # 5MB
            backupCount=5
        )
        error_handler.setLevel(logging.ERROR)
        error_handler.setFormatter(detailed_formatter)
        app.logger.addHandler(error_handler)

        access_handler = TimedRotatingFileHandler(
            'logs/bmh_access.log',
            when='midnight',
            interval=1,
            backupCount=30  # Keep 30 days
        )
        access_handler.setLevel(logging.INFO)
        access_handler.setFormatter(simple_formatter)
        access_logger.addHandler(access_handler)

        security_handler = RotatingFileHandler(
            'logs/bmh_security.log',
            maxBytes=5 * 1024 * 1024,  # 5MB
            backupCount=10
        )
        security_handler.setLevel(logging.WARNING)
        security_handler.setFormatter(detailed_formatter)
        security_logger.addHandler(security_handler)

        business_handler = RotatingFileHandler(
            'logs/bmh_business.log',
            maxBytes=10 * 1024 * 1024,  # 10MB
            backupCount=15
        )
        business_handler.setLevel(logging.INFO)
        business_handler.setFormatter(detailed_formatter)
        business_logger.addHandler(business_handler)
    else:
        access_logger.addHandler(console_handler)
        security_logger.addHandler(console_handler)
        business_logger.addHandler(console_handler)
    
    # Add request context to logs
    @app.before_request
    def log_request():
        """Log incoming requests"""
        # Only log non-static requests
        if not request.path.startswith('/static'):
            g.start_time = time.time()
    
    @app.after_request
    def log_response(response):
        """Log response details"""
        if not request.path.startswith('/static'):
            # Calculate response time
            response_time = time.time() - getattr(g, 'start_time', time.time())
            
            # Log to access log with simple format
            target = redact_target(request.path, request.query_string)
            access_logger.info(
                f"{request.remote_addr} - {request.method} {target} - "
                f"{response.status_code} - {response_time:.3f}s - "
                f"{request.user_agent.string[:100]}"
            )
            
            # Log errors to main app log
            if response.status_code >= 400:
                user_email = getattr(g, 'user_email', 'Anonymous')
                app.logger.warning(
                    f"HTTP {response.status_code} - {request.method} {target} - "
                    f"User: {user_email} - IP: {request.remote_addr}"
                )
        
        return response
    
    # Initialize all loggers
    app.logger.info("BMH Application logging initialized")
    access_logger.info("Access logging initialized")
    security_logger.info("Security logging initialized") 
    business_logger.info("Business logging initialized")
    
    return {
        'app': app.logger,
        'access': access_logger,
        'security': security_logger,
        'business': business_logger
    }

def get_logger(name='bmh'):
    """
    Get a logger instance
    
    Args:
        name: Logger name ('bmh', 'bmh.security', 'bmh.business', 'bmh.access')
    
    Returns:
        Logger instance
    """
    return logging.getLogger(name)

# Convenience functions for different log types
def log_security_event(message, user_email=None, ip_address=None, **kwargs):
    """Log security-related events"""
    security_logger = get_logger('bmh.security')
    extra_info = f" - User: {user_email or 'Unknown'}" if user_email else ""
    ip_info = f" - IP: {ip_address}" if ip_address else ""
    security_logger.warning(f"SECURITY: {message}{extra_info}{ip_info}")

def log_business_event(message, user_email=None, **kwargs):
    """Log business logic events"""
    business_logger = get_logger('bmh.business')
    extra_info = f" - User: {user_email}" if user_email else ""
    business_logger.info(f"BUSINESS: {message}{extra_info}")

def log_user_action(action, user_email, details=None):
    """Log user actions"""
    business_logger = get_logger('bmh.business')
    detail_info = f" - Details: {details}" if details else ""
    business_logger.info(f"USER_ACTION: {action} - User: {user_email}{detail_info}")

# Examples of usage:
# log_security_event("Failed login attempt", user_email="user@example.com", ip_address="192.168.1.1")
# log_business_event("Form submitted", user_email="user@example.com", form_name="form1")
# log_user_action("Login", "user@example.com", "Successful authentication") 