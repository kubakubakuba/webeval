"""WebEval web application: create_app() builds a configured Flask application.

Production entry point is wsgi.py (loads .env, gunicorn wsgi:app); tests call create_app() with
their own configuration.
"""

import logging
import os
import sys

from flask import Flask, jsonify, render_template, session
from markdown import markdown
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.routing import BaseConverter, IntegerConverter

import admin as admin_module
import api as api_module
import git as git_module
import login as login_module
import profile as profile_module
import scoreboard as scoreboard_module
import settings
import sso as sso_module
import task_files
import tasks as tasks_module
from auth import check_admin, validate_session
from extensions import csrf, limiter, mail
from store import app_settings, submissions
from store import tasks as task_store


def create_app(config=None):
	"""Build the application. config (dict) overrides the settings read from the environment."""
	app = Flask(__name__)
	app.config.update(settings.config_from_env())
	if config:
		app.config.update(config)

	if not app.config.get('SECRET_KEY'):
		raise RuntimeError("SECRET_KEY is not set")

	_configure_logging(app)

	# exactly one reverse proxy (Apache / nginx) sits in front of gunicorn
	app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
	# <user_id:...> in routes: a malformed id is a 404, never a database error
	app.url_map.converters['user_id'] = UserIdConverter
	app.url_map.converters['int'] = DatabaseIdConverter

	csrf.init_app(app)
	limiter.init_app(app)
	mail.init_app(app)
	sso_module.init_sso(app)
	git_module.init_git(app)

	# settings that were files in CONFIG_DIR before they moved to the database
	try:
		app_settings.import_legacy_config(app.config['CONFIG_DIR'])
	except Exception:
		app.logger.exception('Importing the old configuration files failed, retried on the next start')

	app.register_blueprint(admin_module.admin_bp)
	app.register_blueprint(login_module.login_bp)
	app.register_blueprint(sso_module.sso_bp, url_prefix='/sso')
	app.register_blueprint(tasks_module.tasks_bp)
	app.register_blueprint(scoreboard_module.scoreboard_bp)
	app.register_blueprint(profile_module.profile_bp)
	# bearer-token and HMAC authenticated, no cookies involved
	csrf.exempt(api_module.api_bp)
	app.register_blueprint(api_module.api_bp)
	csrf.exempt(git_module.git_bp)
	app.register_blueprint(git_module.git_bp, url_prefix='/git')

	# revoked, banned or outdated sessions are dropped before any route sees them
	app.before_request(validate_session)
	app.after_request(_security_headers)
	app.context_processor(lambda: dict(is_admin=check_admin()))
	app.add_template_filter(_localtime, 'localtime')

	app.add_url_rule('/', 'index', index)
	app.add_url_rule('/about', 'about', about)
	app.add_url_rule('/healthz', 'healthz', healthz)
	app.register_error_handler(400, lambda e: (render_template('400.html'), 400))
	app.register_error_handler(403, lambda e: (render_template('403.html'), 403))
	app.register_error_handler(404, lambda e: (render_template('404.html'), 404))

	return app


def _configure_logging(app):
	if not app.testing and not logging.getLogger().handlers:
		logging.basicConfig(
			level=logging.INFO,
			format='%(asctime)s [%(levelname)s] %(message)s',
			handlers=[logging.StreamHandler(sys.stdout)]
		)
	app.logger.setLevel(logging.INFO)


# Scripts only from files (static/js, static/libs and KaTeX from the CDN, with SRI hashes): no inline
# scripts or event handlers, so HTML injected into a page cannot run code. Inline styles stay allowed
# (style attributes in the templates; they cannot run code). Images may come from any HTTPS site,
# task descriptions (Markdown) can link them.
CDN = "https://cdn.jsdelivr.net"
CONTENT_SECURITY_POLICY = "; ".join([
	"default-src 'self'",
	f"script-src 'self' {CDN}",
	f"style-src 'self' 'unsafe-inline' {CDN}",
	f"font-src 'self' data: {CDN}",
	"img-src 'self' data: https:",
	"connect-src 'self'",
	"object-src 'none'",
	"base-uri 'self'",
	"form-action 'self'",
	"frame-ancestors 'none'",
])


class UserIdConverter(BaseConverter):
	"""A user id (UUID) in a URL, passed to the route as a lowercase string."""
	regex = r'[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}'

	def to_python(self, value):
		return value.lower()


class DatabaseIdConverter(IntegerConverter):
	"""<int:...> limited to PostgreSQL integers: /task/99999999999 is a 404, not a database error."""

	def __init__(self, url_map, *args, **kwargs):
		kwargs.setdefault('max', 2**31 - 1)
		super().__init__(url_map, *args, **kwargs)


def _localtime(value, fmt='%d.%m.%Y %H:%M:%S'):
	"""Times are stored in UTC and shown in the server's time zone."""
	if value is None:
		return ''
	return value.astimezone().strftime(fmt)


def _security_headers(response):
	"""Headers that do not depend on the page: the content security policy, no framing
	(clickjacking of the one-click admin actions), no MIME sniffing, no full URLs (verification
	links carry codes) sent to other sites. setdefault keeps anything a route or the reverse proxy
	decided differently."""
	response.headers.setdefault('X-Frame-Options', 'DENY')
	response.headers.setdefault('Content-Security-Policy', CONTENT_SECURITY_POLICY)
	response.headers.setdefault('X-Content-Type-Options', 'nosniff')
	response.headers.setdefault('Referrer-Policy', 'same-origin')
	if settings.get('SESSION_COOKIE_SECURE'):
		response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
	return response


def index():
	is_admin = check_admin()
	userid = session.get('user_id') if 'logged_in' in session else None

	result_codes = submissions.result_codes(userid)
	tasks = []
	for task in task_store.all_tasks(include_unavailable=is_admin):
		task_data = task_files.load(task.path)
		deadline_info = task_files.deadline_info(task_data) if task_data else None

		task_status = None
		result_code = result_codes.get(task.id)
		if result_code is not None:
			if result_code == 0:
				task_status = 'success'
			elif result_code > 0:
				task_status = 'error'
			else:
				task_status = 'waiting'

		tasks.append((task.id, task.name, deadline_info, task_status, task.available))

	return render_template('index.html', sessions=session, tasks=tasks, is_admin=is_admin)


def about():
	# the course description is an optional markdown file next to the page templates
	description = None
	description_file = os.path.join(settings.WEB_DIR, 'templates', 'description.md')
	if os.path.exists(description_file):
		with open(description_file) as f:
			description = markdown(f.read())

	return render_template('about.html', sessions=session, description=description)


# an evaluator reports at least every EVAL_POLL_SECONDS (30) while idle and after every submission
EVALUATOR_STALE_SECONDS = int(os.getenv('HEALTH_EVALUATOR_STALE_SECONDS', '300'))


def healthz():
	"""For monitoring: 200 when the database answers and an evaluator was alive recently, else 503."""
	try:
		state = submissions.health()
	except Exception:
		logging.getLogger(__name__).exception('health check: database unavailable')
		return jsonify({'status': 'error', 'database': False}), 503
	seen = state['evaluator_seen_seconds']
	evaluator_ok = seen is not None and (seen < EVALUATOR_STALE_SECONDS or state['running'] > 0)
	body = dict(state, database=True, evaluator=evaluator_ok, status='ok' if evaluator_ok else 'degraded')
	response = jsonify(body)
	response.headers['Cache-Control'] = 'no-store'
	return response, 200 if evaluator_ok else 503
