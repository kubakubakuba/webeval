"""Database engine and sessions shared by the web application and the evaluator.

The connection settings come from the environment (DB_USER, DB_PASSWORD, DB_HOST, DB_PORT,
DB_DATABASE, DB_SSLMODE); callers load their .env file before the first use. The engine is
created lazily on first use, so it never exists before gunicorn forks its workers.
"""

import os
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session, sessionmaker

_engine = None
_session_factory = None


def url_from_env() -> URL:
	"""Build the database URL from the DB_* environment variables (values are escaped by URL.create)."""
	return URL.create(
		"postgresql+psycopg",
		username=os.getenv("DB_USER"),
		password=os.getenv("DB_PASSWORD"),
		host=os.getenv("DB_HOST", "localhost"),
		port=int(os.getenv("DB_PORT", "5432")),
		database=os.getenv("DB_DATABASE"),
		query={"sslmode": os.getenv("DB_SSLMODE", "prefer"), "connect_timeout": "10"},
	)


def init_engine(url=None, **kwargs) -> Engine:
	"""(Re)create the engine, e.g. with an explicit URL in tests. Defaults to url_from_env()."""
	global _engine, _session_factory
	if _engine is not None:
		_engine.dispose()

	options = dict(
		pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
		max_overflow=int(os.getenv("DB_POOL_MAX_OVERFLOW", "5")),
		pool_pre_ping=True,	#survive database restarts
		pool_recycle=1800,
	)
	options.update(kwargs)
	_engine = create_engine(url if url is not None else url_from_env(), **options)
	_session_factory = sessionmaker(_engine, expire_on_commit=False)
	return _engine


def get_engine() -> Engine:
	if _engine is None:
		init_engine()
	return _engine


def new_session() -> Session:
	if _session_factory is None:
		init_engine()
	return _session_factory()


@contextmanager
def transaction():
	"""A session in a transaction: committed when the block succeeds, rolled back otherwise.

	with transaction() as s:
		s.add(...)
	"""
	session = new_session()
	try:
		with session.begin():
			yield session
	finally:
		session.close()
