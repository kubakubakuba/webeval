"""Shared fixtures.

Database tests need a PostgreSQL server where the test user may create databases:
	TEST_PG_ADMIN_URL=postgresql+psycopg://postgres:postgres@localhost:5432/postgres  (default)
A fresh database is created for the test session, migrated with Alembic from zero and dropped
afterwards; tables are emptied before every test. Without a server these tests are skipped.
"""

import os
import shutil
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN_URL = os.getenv("TEST_PG_ADMIN_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/postgres")

TABLES = "rate_limits, evaluator_heartbeats, audit_log, app_settings, api_keys, submission_statistics, submissions, results, tasks, users"


@pytest.fixture(scope="session")
def db_url():
	"""URL of a fresh, fully migrated test database."""
	from webeval_common import database, migrate

	admin_url = make_url(ADMIN_URL)
	admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
	name = f"webeval_test_{uuid.uuid4().hex[:12]}"
	try:
		with admin.connect() as conn:
			conn.execute(text(f'CREATE DATABASE "{name}"'))
	except OperationalError as e:
		pytest.skip(f"no PostgreSQL server for tests ({ADMIN_URL}): {e.orig}")

	url = admin_url.set(database=name)
	engine = create_engine(url)
	with engine.begin() as conn:
		migrate.upgrade(conn)
	engine.dispose()

	database.init_engine(url)
	yield url

	database.get_engine().dispose()
	with admin.connect() as conn:
		conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
	admin.dispose()


@pytest.fixture(autouse=True)
def _clean_database(request):
	"""Empty all tables before every test that uses the database."""
	if "db_url" not in request.fixturenames and "app" not in request.fixturenames:
		yield
		return
	request.getfixturevalue("db_url")
	from webeval_common import database
	with database.get_engine().begin() as conn:
		conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
	yield


@pytest.fixture(scope="session")
def data_dirs(tmp_path_factory):
	"""Writable copies of the task files and templates, plus an empty CONFIG_DIR."""
	base = tmp_path_factory.mktemp("webeval")
	shutil.copytree(os.path.join(ROOT, "tasks"), base / "tasks")
	shutil.copytree(os.path.join(ROOT, "S_templates"), base / "S_templates")
	(base / "config").mkdir()
	return base


@pytest.fixture(scope="session")
def app(db_url, data_dirs):
	from app import create_app
	app = create_app({
		"TESTING": True,
		"SECRET_KEY": "test-secret",
		"BASE_URL": "http://localhost",
		"TASKS_DIR": str(data_dirs / "tasks"),
		"TEMPLATES_DIR": str(data_dirs / "S_templates"),
		"CONFIG_DIR": str(data_dirs / "config"),
		"SESSION_COOKIE_SECURE": False,
		"RATELIMIT_ENABLED": False,
		"MAIL_SUPPRESS_SEND": True,
		"MAIL_DEFAULT_SENDER": "webeval@example.com",
		"GIT_WEBHOOK_SECRET": "webhook-secret",
		"OIDC_CLIENT_ID": None,
	})
	return app


@pytest.fixture(autouse=True)
def _reset_app_state(request, data_dirs):
	"""Per-test state outside the database: files in CONFIG_DIR, rate limits."""
	yield
	if "app" not in request.fixturenames:
		return
	config = data_dirs / "config"
	for path in config.iterdir():
		if path.is_dir():
			shutil.rmtree(path)
		elif path.name != "git_mapping.toml":
			path.unlink()
	from ratelimit import limiter
	if getattr(limiter, "_storage", None) is not None:	# only exists while rate limiting is enabled
		limiter.reset()


@pytest.fixture
def client(app):
	return app.test_client()


@pytest.fixture
def make_client(app):
	"""Additional independent browsers."""
	return app.test_client
