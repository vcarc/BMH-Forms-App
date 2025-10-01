from flask import render_template
from app.blueprints.legal import bp

@bp.route('/termos-de-uso')
def termos_uso():
    """Display the Terms of Use page."""
    return render_template('legal/termos_uso.html')

@bp.route('/privacidade')
def privacidade():
    """Política de Privacidade page"""
    return render_template('legal/politica_privacidade.html') 