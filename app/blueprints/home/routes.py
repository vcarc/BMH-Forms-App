from flask import render_template, request, redirect, url_for, flash, session
from app.blueprints.home import bp

@bp.route('/')
def home():
    """Display the home page."""
    if 'user_email' not in session or 'user_id' not in session:
        return redirect(url_for('auth.login'))
    return render_template('home/home.html')

@bp.route('/test-flash-display')
def test_flash_display():
    """Test page for FlashDisplay utility"""
    return render_template('test_flash_display.html') 