from flask import Blueprint

bp = Blueprint('self_evaluation', __name__)

from app.blueprints.self_evaluation import routes




