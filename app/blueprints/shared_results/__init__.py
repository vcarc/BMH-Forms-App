from flask import Blueprint

bp = Blueprint('shared_results', __name__)

from app.blueprints.shared_results import routes 