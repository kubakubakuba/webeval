from flask import session, redirect, url_for, render_template, request
from functools import wraps
import db as db


def start_session(user_id, username, login_method):
	"""Log the user in. Every login path goes through here.

	Anything left in the session from before the login is dropped. The user's current
	session_version is recorded so the session can be revoked server-side."""
	state = db.get_session_state(user_id)
	session.clear()
	session['logged_in'] = True
	session['user_id'] = str(user_id)
	session['username'] = username
	session['login_method'] = login_method
	session['session_version'] = state[0] if state else None


def validate_session():
	"""Runs before every request: drop a session whose user was deleted, banned or unverified,
	or whose session_version is outdated (logout everywhere, password reset, ban).

	Sessions created before session_version existed carry none and are dropped too."""
	if request.endpoint == 'static' or 'user_id' not in session:
		return

	state = db.get_session_state(session['user_id'])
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
			return redirect(url_for('login'))
		return f(*args, **kwargs)
	return decorated_function


def admin_required(f):
	"""Decorator to require user to be admin."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		if 'logged_in' not in session:
			return redirect(url_for('login'))
		
		userid = session.get('user_id')
		if userid is None:
			return render_template('403.html'), 403
			
		is_admin = db.is_admin_by_id(userid)
		is_admin = is_admin[0] if is_admin else False
		
		if not is_admin:
			return render_template('403.html'), 403
		
		return f(*args, **kwargs)
	return decorated_function


def check_banned(f):
	"""Decorator to check if user is banned and log them out."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		if 'user_id' in session:
			is_banned = db.is_user_banned(session['user_id'])
			if is_banned:
				session.clear()
				return redirect(url_for('login'))
		return f(*args, **kwargs)
	return decorated_function


def api_key_required(f):
	@wraps(f)
	def decorated_function(*args, **kwargs):
		auth_header = request.headers.get('Authorization')
		
		if not auth_header or not auth_header.startswith('Bearer '):
			return {'error': 'Missing or invalid authorization header'}, 401
		
		api_key = auth_header.replace('Bearer ', '', 1)
		
		if not db.verify_api_key(api_key):
			return {'error': 'Invalid or inactive API key'}, 401
		
		return f(*args, **kwargs)
	return decorated_function

def user_api_key_required(f):
	"""Decorator to require a valid user API key for authentication."""
	@wraps(f)
	def decorated_function(*args, **kwargs):
		auth_header = request.headers.get('Authorization')
		
		if not auth_header or not auth_header.startswith('Bearer '):
			return {'error': 'Missing or invalid authorization header. Use: Authorization: Bearer <api_key>'}, 401
		
		api_key = auth_header.replace('Bearer ', '', 1)
		
		# Verify user API key and get user info
		user_info = db.verify_user_api_key(api_key)
		
		if not user_info:
			return {'error': 'Invalid, expired, or revoked API key'}, 401
		
		user_id, username, verified, can_submit = user_info
		
		if not verified:
			return {'error': 'User account is not verified'}, 403
		
		if not can_submit:
			return {'error': 'User account cannot submit tasks'}, 403
		
		# Pass user info to the wrapped function
		return f(user_id=user_id, username=username, *args, **kwargs)
	
	return decorated_function
