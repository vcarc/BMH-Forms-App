from flask import Blueprint

bp = Blueprint('legal', __name__)

from app.blueprints.legal import routes 