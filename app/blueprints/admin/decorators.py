from functools import wraps
from flask import session, flash, redirect, url_for
from app.extensions import db
from app.models import User


def current_user_is_admin():
    """Whether the logged-in user is an administrator right now.

    session['is_admin'] is a copy taken at login and lasts as long as the session, so it keeps granting access after an admin is demoted or removed.
    Authorization decisions read the database instead, as admin_required does.
    """
    user_id = session.get('user_id')
    if user_id is None:
        return False
    user = db.session.get(User, user_id)
    return bool(user and user.is_admin)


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