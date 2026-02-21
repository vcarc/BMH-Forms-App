from flask import Blueprint

bp = Blueprint('compare', __name__)

from app.blueprints.compare import routes
