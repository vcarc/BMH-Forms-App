from flask import Blueprint

bp = Blueprint('forms_management', __name__)

from app.blueprints.forms_management import routes  # Import routes after blueprint creation to avoid circular imports 