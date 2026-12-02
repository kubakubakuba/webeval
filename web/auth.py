import hashlib
import time
from functools import wraps
from urllib.parse import urlsplit

from flask import current_app, jsonify, redirect, render_template, request, session, url_for

from store import api_keys, audit, users

# editing task files, templates and API keys needs a password (or SSO) confirmation this recent;
# every such action extends it
REAUTH_SECONDS = 30 * 60


def start_session(user_id, username, login_method):
	"""Log the user in. Every login path goes through here.

	Anything left in the session from before the login is dropped. The user's current
	session_version is recorded so the session can be revoked server-side."""
	state = users.session_state(user_id)
	session.clear()
	session['logged_in'] = True
	session['user_id'] = str(user_id)
	session['username'] = username
	session['login_method'] = login_method
	session['session_version'] = state[0] if state else None
	session['auth_time'] = int(time.time())


def validate_session():
	"""Runs before every request: drop a session whose user was deleted, banned or unverified,
	or whose session_version is outdated (logout everywhere, password reset, ban).

	Sessions created before session_version existed carry none and are dropped too."""
	if request.endpoint == 'static' or 'user_id' not in session:
		return

	state = users.session_state(session['user_id'])
	if state is None:
		session.clear()
		return

	session_version, verified, banned = state
	if banned or not verified or session.get('session_version') != session_version:
		session.clear()


def login_required(f):
	"""Decorator to require user to be logged in."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		if 'logged_in' not in session:
			return redirect(url_for('login.login'))
		return f(*args, **kwargs)
	return decorated_function


def check_admin() -> bool:
	"""Is the current session an administrator's?"""
	if 'logged_in' not in session:
		return False

	return users.is_admin(session.get('user_id'))


def _audit_details():
	"""The submitted form, with long values (file contents) replaced by their size and digest."""
	details = {}
	for key, value in request.form.items():
		if key == 'csrf_token':
			continue
		if len(value) > 200:
			value = {'length': len(value), 'sha256': hashlib.sha256(value.encode()).hexdigest()}
		details[key] = value
	for key, file in request.files.items():
		details[key] = {'filename': file.filename}
	return details


def record_admin_action(action, status=None, target=None, details=None):
	try:
		details = dict(details or {})
		if status is not None:
			details['status'] = status
		audit.record(action, actor_id=session.get('user_id'), actor=session.get('username'),
			target=target, details=details or None, ip=request.remote_addr)
	except Exception:
		# the action itself has happened, it must not look failed
		current_app.logger.exception('Writing the audit log failed: %s', action)


def admin_required(f):
	"""Decorator to require user to be admin. State-changing requests are written to the audit log."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		if 'logged_in' not in session:
			return redirect(url_for('login.login'))

		if not users.is_admin(session.get('user_id')):
			return render_template('403.html'), 403

		response = f(*args, **kwargs)
		if request.method not in ('GET', 'HEAD', 'OPTIONS'):
			status = current_app.make_response(response).status_code
			record_admin_action(request.endpoint, status=status,
				target=', '.join(f'{k}={v}' for k, v in kwargs.items()) or None, details=_audit_details())
		return response
	return decorated_function


def _local_referrer():
	"""The page a form was sent from, as a local path (login.safe_next refuses full URLs)."""
	parts = urlsplit(request.referrer or '')
	if parts.netloc != request.host or not parts.path.startswith('/'):
		return None
	return parts.path + ('?' + parts.query if parts.query else '')


def recent_login_required(f):
	"""Decorator: the user confirmed their identity (login or /reauth) within REAUTH_SECONDS."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		now = int(time.time())
		if now - session.get('auth_time', 0) > REAUTH_SECONDS:
			if request.method == 'GET' or request.headers.get('Sec-Fetch-Mode') == 'navigate':
				next_url = request.full_path.rstrip('?') if request.method == 'GET' else _local_referrer()
				return redirect(url_for('login.reauth', next=next_url))
			return jsonify({'error': 'Please confirm your password first: open /reauth in another tab, then try again.'}), 403
		session['auth_time'] = now
		return f(*args, **kwargs)
	return decorated_function


def check_banned(f):
	"""Decorator to check if user is banned and log them out."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		if 'user_id' in session:
			user = users.get(session['user_id'])
			if user is None or user.banned:
				session.clear()
				return redirect(url_for('login.login'))
		return f(*args, **kwargs)
	return decorated_function


def api_key_required(f):
	@wraps(f)
	def decorated_function(*args, **kwargs):
		auth_header = request.headers.get('Authorization')
		
		if not auth_header or not auth_header.startswith('Bearer '):
			return {'error': 'Missing or invalid authorization header'}, 401
		
		api_key = auth_header.replace('Bearer ', '', 1)
		
		key = api_keys.verify(api_key)
		if key is None:
			return {'error': 'Invalid or inactive API key'}, 401

		response = f(*args, **kwargs)
		if request.method not in ('GET', 'HEAD', 'OPTIONS'):
			data = request.get_json(silent=True)
			data = data if isinstance(data, dict) else {}
			status = current_app.make_response(response).status_code
			try:
				audit.record(request.endpoint, actor=f'API key {key.id}', ip=request.remote_addr,
					target=f"username={data.get('username')}, task_id={data.get('task_id')}",
					details={'status': status, 'description': key.description})
			except Exception:
				current_app.logger.exception('Writing the audit log failed: %s', request.endpoint)
		return response
	return decorated_function

def user_api_key_required(f):
	"""Decorator to require a valid user API key for authentication."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		auth_header = request.headers.get('Authorization')
		
		if not auth_header or not auth_header.startswith('Bearer '):
			return {'error': 'Missing or invalid authorization header. Use: Authorization: Bearer <api_key>'}, 401
		
		api_key = auth_header.replace('Bearer ', '', 1)
		
		user = users.by_api_key(api_key)

		if user is None:
			return {'error': 'Invalid, expired, or revoked API key'}, 401

		if not user.verified:
			return {'error': 'User account is not verified'}, 403

		if not user.can_submit:
			return {'error': 'User account cannot submit tasks'}, 403

		# Pass user info to the wrapped function
		return f(user_id=user.id, username=user.username, *args, **kwargs)
	
	return decorated_function
