from flask import render_template, redirect, url_for, session
from app.blueprints.home import bp

@bp.route('/')
def home():
    """Display the home page."""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    return render_template('home/home.html')
