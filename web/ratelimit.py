"""Rate limiting for login, verification and submission endpoints (per client IP).

The counters are kept in the database and shared by all gunicorn workers (ratelimit_storage.py);
RATELIMIT_STORAGE_URI can point elsewhere (e.g. redis://localhost:6379, or memory:// per worker).
"""

from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

import ratelimit_storage  # noqa: F401  (registers the webeval-postgres:// storage)

limiter = Limiter(key_func=get_remote_address)

LOGIN_LIMIT = "10 per minute"
REGISTER_LIMIT = "10 per hour"
VERIFY_LIMIT = "30 per hour"
RESET_LIMIT = "5 per hour"
SUBMIT_LIMIT = "10 per minute"
API_LIMIT = "60 per minute"
