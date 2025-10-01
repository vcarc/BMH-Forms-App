from functools import wraps
from flask import session, flash, redirect, url_for
from app.models import User

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_email' not in session:
            flash('Por favor, faça login para acessar esta página.', 'error')
            return redirect(url_for('auth.login'))
            
        # Get the user from database
        user = User.query.filter_by(email=session['user_email']).first()
        
        if not user or not user.is_admin:
            flash('Você não tem permissão para acessar esta página.', 'error')
            return redirect(url_for('home.home'))
            
        return f(*args, **kwargs)
    return decorated_function 