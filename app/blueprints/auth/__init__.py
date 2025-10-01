from flask import Blueprint

bp = Blueprint('auth', __name__)

from app.blueprints.auth import routes  # Import routes after blueprint creation to avoid circular imports
