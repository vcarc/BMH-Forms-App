from flask import render_template, jsonify, request, current_app, flash, redirect, session, url_for
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException
import logging

# Blueprints whose POST routes all require a signed-in user (tests/integration/api/test_csrf.py checks every one).
SIGN_IN_BLUEPRINTS = frozenset({'admin', 'compare', 'forms_management', 'results', 'self_evaluation'})


def signed_out_page_submission(error):
    """True when a browser submitted a signed-in page's form without a session. Browsers set Sec-Fetch-Mode themselves and
    scripts cannot send 'navigate', so a fetch call, or a browser without the header, keeps the normal error answer."""
    return (
        error.description == 'The CSRF session token is missing.'
        and 'user_id' not in session
        and request.blueprint in SIGN_IN_BLUEPRINTS
        and request.headers.get('Sec-Fetch-Mode') == 'navigate'
    )


def get_error_config(error_code):
    """Get error configuration for different error codes"""
    error_configs = {
        '400': {
            'error_title': 'Algo deu errado',
            'error_message': 'Não conseguimos processar sua solicitação. Verifique os dados e tente novamente.'
        },
        '403': {
            'error_title': 'Acesso restrito',
            'error_message': 'Você não tem permissão para acessar esta página no momento.'
        },
        '404': {
            'error_title': 'Página não encontrada',
            'error_message': 'A página que você está procurando não existe ou foi movida para outro local.'
        },
        '429': {
            'error_title': 'Muitas tentativas',
            'error_message': 'Você fez muitas tentativas recentemente. Aguarde alguns minutos antes de tentar novamente.'
        },
        '500': {
            'error_title': 'Erro interno',
            'error_message': 'Algo não funcionou como esperado. Nossa equipe foi notificada e está trabalhando na solução.'
        },
        '502': {
            'error_title': 'Serviço temporariamente indisponível',
            'error_message': 'O servidor não conseguiu responder. Tente novamente em instantes ou volte ao início.'
        },
        '503': {
            'error_title': 'Serviço temporariamente indisponível',
            'error_message': 'Estamos fazendo uma manutenção rápida. Tente novamente em alguns minutos.'
        }
    }
    
    return error_configs.get(str(error_code), {
        'error_title': 'Erro inesperado',
        'error_message': 'Algo não funcionou como esperado. Tente novamente ou entre em contato com o suporte.'
    })

def register_error_handlers(app):
    """Register all error handlers for the application"""
    
    @app.errorhandler(404)
    def not_found(error):
        """Handle 404 Not Found errors"""
        if request.path.startswith('/api/'):
            return jsonify({
                'error': 'Not found',
                'message': 'The requested resource was not found'
            }), 404
        
        config = get_error_config('404')
        return render_template('errors/error.html', 
                             error_code='404',
                             **config), 404
    
    @app.errorhandler(403)
    def forbidden(error):
        """Handle 403 Forbidden errors"""
        if request.path.startswith('/api/'):
            return jsonify({
                'error': 'Forbidden',
                'message': 'You do not have permission to access this resource'
            }), 403
        
        config = get_error_config('403')
        return render_template('errors/error.html', 
                             error_code='403',
                             **config), 403
    
    @app.errorhandler(500)
    def internal_error(error):
        """Handle 500 Internal Server errors"""
        # Log the error for debugging
        current_app.logger.error(f'Internal server error: {error}', exc_info=True)
        
        if request.path.startswith('/api/'):
            return jsonify({
                'error': 'Internal server error',
                'message': 'An unexpected error occurred'
            }), 500
        
        config = get_error_config('500')
        return render_template('errors/error.html', 
                             error_code='500',
                             **config), 500
    
    @app.errorhandler(429)
    def rate_limit_exceeded(error):
        """Handle 429 Too Many Requests errors (rate limiting)"""
        if request.path.startswith('/api/'):
            return jsonify({
                'error': 'Rate limit exceeded',
                'message': 'Too many requests. Please try again later.'
            }), 429
        
        config = get_error_config('429')
        return render_template('errors/error.html', 
                             error_code='429',
                             **config), 429
    
    @app.errorhandler(400)
    def bad_request(error):
        """Handle 400 Bad Request errors"""
        if request.path.startswith('/api/'):
            return jsonify({
                'error': 'Bad request',
                'message': 'The request was invalid'
            }), 400
        
        config = get_error_config('400')
        return render_template('errors/error.html', 
                             error_code='400',
                             **config), 400
    
    @app.errorhandler(CSRFError)
    def csrf_failed(error):
        """The submission stays rejected. The login page refreshes its token first, so this is a failure, not an old page."""
        if signed_out_page_submission(error):
            flash('Por favor, faça login para acessar esta página.', 'error')
            return redirect(url_for('auth.login'), code=303)
        if request.endpoint != 'auth.login':
            return bad_request(error)

        from app.blueprints.auth.utils import sanitize_input
        from app.services.auth_service import AuthService

        email = sanitize_input(request.form.get('email', ''), max_length=254)
        flash('Não foi possível entrar no momento. Tente novamente.', 'error')
        return render_template('auth/login.html', **AuthService().get_login_page_context(email)), 400

    # Handle database connection errors
    @app.errorhandler(Exception)
    def handle_exception(error):
        """Handle unexpected exceptions"""
        # HTTP errors without a handler of their own (405, 413...) keep their status and headers: not a server failure.
        if isinstance(error, HTTPException):
            return error

        current_app.logger.error(f'Unhandled exception: {error}', exc_info=True)
        
        # Check if it's a database connection error
        if 'connection' in str(error).lower() or 'database' in str(error).lower():
            if request.path.startswith('/api/'):
                return jsonify({
                    'error': 'Database connection error',
                    'message': 'Service temporarily unavailable'
                }), 503
            
            config = get_error_config('503')
            return render_template('errors/error.html', 
                                 error_code='503',
                                 **config), 503
        
        # For all other exceptions, return 500
        if request.path.startswith('/api/'):
            return jsonify({
                'error': 'Internal server error',
                'message': 'An unexpected error occurred'
            }), 500
        
        config = get_error_config('500')
        return render_template('errors/error.html', 
                             error_code='500',
                             **config), 500 