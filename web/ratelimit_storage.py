"""Rate limit counters in PostgreSQL, shared by all gunicorn workers (and hosts).

The default storage of Flask-Limiter keeps the counters in each worker's memory, so with N workers
a client gets N times the limit. The limited endpoints (login, registration, password reset,
submissions) are rare enough for the application database; no extra service is needed.

Used with RATELIMIT_STORAGE_URI = "webeval-postgres://" (the default, see settings.py) and the
fixed-window strategy (Flask-Limiter's default).
"""

import random
import time

from limits.storage import Storage
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from webeval_common import database
from webeval_common.models import RateLimit

_INCR = text("""
	INSERT INTO rate_limits (key, count, expires_at)
	VALUES (:key, :amount, now() + make_interval(secs => :expiry))
	ON CONFLICT (key) DO UPDATE SET
		count = CASE WHEN rate_limits.expires_at <= now() THEN EXCLUDED.count
			ELSE rate_limits.count + EXCLUDED.count END,
		expires_at = CASE WHEN rate_limits.expires_at <= now() THEN EXCLUDED.expires_at
			ELSE rate_limits.expires_at END
	RETURNING count
""")


class PostgresStorage(Storage):
	STORAGE_SCHEME = ["webeval-postgres"]

	def __init__(self, uri=None, wrap_exceptions=False, **options):
		super().__init__(uri, wrap_exceptions=wrap_exceptions, **options)

	@property
	def base_exceptions(self):
		return SQLAlchemyError

	def incr(self, key, expiry, amount=1):
		with database.transaction() as session:
			count = session.execute(_INCR, {"key": key[:255], "amount": amount, "expiry": float(expiry)}).scalar_one()
			if random.random() < 0.01:
				# expired windows are reset by the next hit anyway, this only keeps the table small
				session.execute(delete(RateLimit).where(RateLimit.expires_at < func.now()))
		return count

	def get(self, key):
		with database.transaction() as session:
			return session.scalar(select(RateLimit.count)
				.where(RateLimit.key == key[:255], RateLimit.expires_at > func.now())) or 0

	def get_expiry(self, key):
		with database.transaction() as session:
			expires_at = session.scalar(select(RateLimit.expires_at).where(RateLimit.key == key[:255]))
		return expires_at.timestamp() if expires_at is not None else time.time()

	def check(self):
		try:
			with database.transaction() as session:
				session.execute(text("SELECT 1"))
			return True
		except SQLAlchemyError:
			return False

	def reset(self):
		with database.transaction() as session:
			return session.execute(delete(RateLimit)).rowcount

	def clear(self, key):
		with database.transaction() as session:
			session.execute(delete(RateLimit).where(RateLimit.key == key[:255]))
