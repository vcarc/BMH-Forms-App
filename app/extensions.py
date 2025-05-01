"""Flask extensions module.

This module contains all Flask extensions used by the application.
Extensions are instantiated here and initialized in the application factory.
"""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

# Initialize rate limiter
limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["1000 per day"],
    storage_uri="memory://"
) 