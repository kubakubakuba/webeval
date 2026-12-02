"""Configuration of the web application.

config_from_env() is the only place that reads the environment; create_app() puts the result into
app.config, and request code reads it back through the helpers below (never os.getenv).
"""

import os

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(WEB_DIR)


def _bool(value, default=False):
	if value is None:
		return default
	return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def config_from_env(env=None):
	"""All settings of the application, read from the environment (os.environ by default)."""
	env = os.environ if env is None else env
	base_url = env.get('BASE_URL', 'https://eval.comparch.edu.cvut.cz').rstrip('/')

	return {
		'SECRET_KEY': env.get('SECRET_KEY'),
		'BASE_URL': base_url,

		# data directories; config/ holds the files the admin panel writes (filters, submission switch)
		'TASKS_DIR': env.get('TASKS_DIR', os.path.join(PROJECT_DIR, 'tasks')),
		'TEMPLATES_DIR': env.get('TEMPLATES_DIR', os.path.join(PROJECT_DIR, 'S_templates')),
		'CONFIG_DIR': env.get('CONFIG_DIR', os.path.join(WEB_DIR, 'config')),

		# hard cap for every request body; submitted sources are limited further per task
		'MAX_CONTENT_LENGTH': int(env.get('MAX_REQUEST_BYTES', 1024 * 1024)),
		# default source size limit, a task can lower it with [task] max_source_bytes
		'MAX_SOURCE_BYTES': int(env.get('MAX_SOURCE_BYTES', 64 * 1024)),
		# queued (not yet evaluated) submissions allowed per user and in total
		'MAX_PENDING_PER_USER': int(env.get('MAX_PENDING_PER_USER', 3)),
		'MAX_PENDING_TOTAL': int(env.get('MAX_PENDING_TOTAL', 500)),

		'SESSION_COOKIE_HTTPONLY': True,
		'SESSION_COOKIE_SAMESITE': 'Lax',
		'SESSION_COOKIE_SECURE': _bool(env.get('SESSION_COOKIE_SECURE'), base_url.startswith('https://')),
		'PERMANENT_SESSION_LIFETIME': 14 * 24 * 3600,
		# CSRF tokens stay valid for the whole session (editing a solution can take long)
		'WTF_CSRF_TIME_LIMIT': None,

		# counters shared by all workers in the database (ratelimit_storage.py); memory:// counts per worker
		'RATELIMIT_STORAGE_URI': env.get('RATELIMIT_STORAGE_URI', 'webeval-postgres://'),

		'MAIL_SERVER': env.get('MAIL_SERVER'),
		'MAIL_PORT': int(env.get('MAIL_PORT') or 465),
		'MAIL_USE_TLS': _bool(env.get('MAIL_USE_TLS')),
		'MAIL_USE_SSL': _bool(env.get('MAIL_USE_SSL')),
		'MAIL_USERNAME': env.get('MAIL_USERNAME'),
		'MAIL_PASSWORD': env.get('MAIL_PASSWORD'),
		'MAIL_DEFAULT_SENDER': env.get('MAIL_DEFAULT_SENDER'),

		'OIDC_CLIENT_ID': env.get('OIDC_CLIENT_ID'),
		'OIDC_CLIENT_SECRET': env.get('OIDC_CLIENT_SECRET'),
		'OIDC_SERVER_URL': env.get('OIDC_SERVER_URL', 'https://auth-test.fel.cvut.cz'),
		'OIDC_REDIRECT_URI': env.get('OIDC_REDIRECT_URI') or f"{base_url}/sso/callback",

		'GIT_WEBHOOK_SECRET': env.get('GIT_WEBHOOK_SECRET'),
		'GIT_PROVIDER_TOKEN': env.get('GIT_PROVIDER_TOKEN'),
		'GITHUB_TOKEN': env.get('GITHUB_TOKEN'),
	}


# --- accessors for request code -------------------------------------------------------------

def _config():
	from flask import current_app
	return current_app.config


def tasks_dir():
	return _config()['TASKS_DIR']


def templates_dir():
	return _config()['TEMPLATES_DIR']


def base_url():
	return _config()['BASE_URL']


def config_path(*parts):
	"""Path inside the writable configuration directory (CONFIG_DIR)."""
	return os.path.join(_config()['CONFIG_DIR'], *parts)


def get(key, default=None):
	return _config().get(key, default)
