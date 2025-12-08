from flask import render_template, redirect, url_for, session, request, flash, jsonify, make_response
from datetime import datetime, timedelta
from app.blueprints.dashboard import bp
from app.models import User, Patient, FormResult
from app.extensions import db
from app.blueprints.forms.utils import get_user_form_results
from app.services.form_status_service import FormStatusService
from app.services.dashboard_service import DashboardService
from app.services.dashboard_filters import DashboardFilters
import json

# Removed convert_utc_to_local - using TimeService.utc_to_local instead

@bp.route('/')
def index():
    """Dashboard route - displays form results for the logged-in professional."""
    # Authentication check
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    
    user_id = session['user_id']
    user = db.session.get(User, user_id)
    
    if not user:
        flash('Usuário não encontrado.', 'error')
        return redirect(url_for('auth.login'))
    
    # Extract filter parameters from request using type-safe filters
    filters = DashboardFilters.from_request_args(request.args)
    
    # Use DashboardService to get all dashboard data
    dashboard_service = DashboardService()
    dashboard_data = dashboard_service.get_dashboard_data(user_id, filters)
    
    # Get personal self-evaluation results (grouped by date)
    personal_results_grouped = dashboard_service.get_personal_results(user_id)
    dashboard_data['personal_results_grouped'] = personal_results_grouped
    
    # Render template with all data
    response = make_response(render_template('dashboard/dashboard.html', **dashboard_data))
    
    # Add cache-busting headers to ensure fresh data
    # This prevents browser from caching the HTML response
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    
    return response