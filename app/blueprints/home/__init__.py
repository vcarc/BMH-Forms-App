from flask import Blueprint

bp = Blueprint('home', __name__)

from app.blueprints.home import routes 