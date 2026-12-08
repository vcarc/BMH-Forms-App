"""
Clean response utilities for forms.
Single responsibility: handle JSON/HTML responses consistently.
"""
from flask import request, jsonify, redirect, url_for, flash
from typing import Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)


# Internal validation reasons stay in English in the logs; only the user sees these.
DISPLAY_MESSAGES = {
    "Missing token or professional ID": "Link de acesso incompleto. Abra novamente o link recebido.",
    "Invalid professional access": "Este link não é válido para este profissional.",
    "Form name mismatch": "Este link não corresponde a este formulário.",
    "Internal validation error": "Não foi possível validar o acesso. Tente novamente.",
    "Error checking form completion status":
        "Não foi possível verificar se o formulário foi concluído. Tente novamente.",
}


class ResponseHelper:
    """Consistent response handling for form endpoints."""
    
    @staticmethod
    def is_json_request() -> bool:
        """
        Detect if client expects JSON response.
        
        Returns:
            bool: True if JSON expected
        """
        content_type = request.headers.get('Content-Type', '')
        accept_header = request.headers.get('Accept', '')
        
        return (
            content_type == 'application/json' or
            'application/json' in accept_header
        )
    
    @staticmethod
    def success_response(data: Optional[Dict[str, Any]] = None, 
                        redirect_url: Optional[str] = None) -> Any:
        """
        Return success response (JSON or redirect).
        
        Args:
            data: Success data for JSON response
            redirect_url: URL for redirect (HTML response)
            
        Returns:
            Flask response object
        """
        if ResponseHelper.is_json_request():
            response_data = {'success': True}
            if data:
                response_data.update(data)
            if redirect_url:
                response_data['redirect_url'] = redirect_url
            
            logger.info(f"Returning JSON success: {response_data}")
            return jsonify(response_data)
        else:
            if redirect_url:
                return redirect(redirect_url)
            else:
                # Fallback to login if no redirect specified
                return redirect(url_for('auth.login'))
    
    @staticmethod
    def error_response(message: str, status_code: int = 400, 
                      category: str = 'error',
                      redirect_url: Optional[str] = None) -> Any:
        """
        Return error response (JSON or redirect with flash).
        
        Args:
            message: Error message
            status_code: HTTP status code
            category: Flash message category
            redirect_url: URL for redirect (HTML response)
            
        Returns:
            Flask response object
        """
        shown = DISPLAY_MESSAGES.get(message, message)
        if ResponseHelper.is_json_request():
            response_data = {
                'success': False,
                'flash_message': shown,
                'flash_category': category
            }
            
            logger.error(f"Returning JSON error {status_code}: {message}")
            return jsonify(response_data), status_code
        else:
            flash(shown, category)
            if redirect_url:
                return redirect(redirect_url)
            else:
                # Default redirect to login for HTML requests
                return redirect(url_for('auth.login'))
    
    @staticmethod
    def validation_error(message: str) -> Any:
        """
        Return validation error response.
        
        Args:
            message: Validation error message
            
        Returns:
            Flask response object
        """
        return ResponseHelper.error_response(message, status_code=400)
    
    @staticmethod
    def unauthorized_error(message: str = "Acesso negado") -> Any:
        """
        Return unauthorized error response.
        
        Args:
            message: Unauthorized error message
            
        Returns:
            Flask response object
        """
        return ResponseHelper.error_response(message, status_code=403)
    
    @staticmethod
    def internal_error(message: str = "Erro interno") -> Any:
        """
        Return internal server error response.
        
        Args:
            message: Internal error message
            
        Returns:
            Flask response object
        """
        return ResponseHelper.error_response(message, status_code=500)
    
    @staticmethod
    def form_redirect_response(form_name: str, endpoint: str, 
                              token: str, prof_id: int) -> Any:
        """
        Create form-specific redirect response.
        
        Args:
            form_name: Name of the form
            endpoint: Endpoint name (e.g., 'question', 'show_completion')
            token: Form token
            prof_id: Professional ID
            
        Returns:
            Flask response object
        """
        redirect_url = url_for(f'{form_name}.{endpoint}', token=token, prof=prof_id)
        return ResponseHelper.success_response(redirect_url=redirect_url)
    
    @staticmethod
    def question_redirect_response(form_name: str, question_number: int,
                                  token: str, prof_id: int) -> Any:
        """
        Create question-specific redirect response.
        
        Args:
            form_name: Name of the form
            question_number: Question number to redirect to
            token: Form token
            prof_id: Professional ID
            
        Returns:
            Flask response object
        """
        redirect_url = url_for(f'{form_name}.question', 
                              question_number=question_number,
                              token=token, prof=prof_id)
        return ResponseHelper.success_response(redirect_url=redirect_url)