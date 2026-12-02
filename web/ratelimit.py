"""Rate limiting for login, verification and submission endpoints (per client IP).

Limits are kept in memory per gunicorn worker unless RATELIMIT_STORAGE_URI points to shared
storage (e.g. redis://localhost:6379).
"""

import os
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

limiter = Limiter(
	key_func=get_remote_address,
	storage_uri=os.getenv('RATELIMIT_STORAGE_URI', 'memory://'),
)

LOGIN_LIMIT = "10 per minute"
REGISTER_LIMIT = "10 per hour"
VERIFY_LIMIT = "30 per hour"
RESET_LIMIT = "5 per hour"
SUBMIT_LIMIT = "10 per minute"
API_LIMIT = "60 per minute"
