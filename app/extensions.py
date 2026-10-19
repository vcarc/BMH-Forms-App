"""Flask extensions module.

This module contains all Flask extensions used by the application.
Extensions are instantiated here and initialized in the application factory.
"""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_sqlalchemy import SQLAlchemy
from flask_caching import Cache
from flask_apscheduler import APScheduler
from flask_wtf.csrf import CSRFProtect

# Initialize SQLAlchemy
db = SQLAlchemy()

# Initialize rate limiter
limiter = Limiter(
    key_func=get_remote_address,
)

# Initialize caching
cache = Cache()

# Initialize scheduler
scheduler = APScheduler()

# Protect form and AJAX mutations; TestingConfig explicitly disables enforcement.
csrf = CSRFProtect()
