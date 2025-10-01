from flask import Blueprint

bp = Blueprint('admin', __name__)

from app.blueprints.admin import routes  # Import routes after blueprint creation to avoid circular imports 