from flask import Blueprint, render_template, request, redirect, session, current_app
from flask_mail import Message
from extensions import mail
import settings
import hmac
import secrets
import string
import passwords
from store import users
import time
from auth import login_required, start_session
from ratelimit import limiter, LOGIN_LIMIT, REGISTER_LIMIT, VERIFY_LIMIT, RESET_LIMIT
import re

login_bp = Blueprint('login', __name__)


def send_email(subject, recipient, body, html):
	"""Send an email using Flask-Mail."""
	try:
		msg = Message(subject, recipients=recipient)
		msg.body = body
		msg.html = html
		mail.send(msg)
	except Exception:
		current_app.logger.exception('Sending email failed')
		return False
	return True


def generate_code():
	"""Generate an 8 character verification / reset code."""
	return ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))


def read_code(form):
	"""Read the code entered into the four verification inputs."""
	return ''.join(form.get(f'verification{i}', '') for i in range(4)).strip().upper()


@login_bp.route('/register', methods=['GET', 'POST'])
@limiter.limit(REGISTER_LIMIT, methods=['POST'])
def register():
	"""Handle user registration."""
	if request.method == 'POST':
		URL = settings.base_url()
		username = request.form['username']
		password = request.form['password']
		email = request.form['email']

		if not re.match(r'^[a-zA-Z0-9_-]+$', username):
			return render_template('register.html',	sessions=session, error='Username can only contain alphanumerical characters, dashes or underlines.')

		if not re.match(r'^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$', email):
			return render_template('register.html', sessions=session, error='Invalid email address entered.')
		
		if len(username) > 22:
			return render_template('register.html', sessions=session, error='Username too long.')

		policy_error = passwords.password_policy_error(password, username)
		if policy_error:
			return render_template('register.html', sessions=session, error=policy_error)

		hashed_password = passwords.hash_password(password)
		hashed_email = passwords.hash_email(email)

		token = generate_code()

		# create the account first: no verification email is sent for a username that is taken
		if not users.register(username, hashed_password, hashed_email, token):
			return render_template('register.html', sessions=session, error='Username is already taken')

		subject = "Verify your email address"
		recipients = [email]
		body = f"Click the link to verify your email address: {URL}/verify/{token}/{username}"
		token_parts = [token[i:i+2] for i in range(0, len(token), 2)]
		html = f"""
		<div style='max-width: 600px; margin: 30px auto; text-align: center;'>
			<h2 style='font-size: 20px; margin-bottom: 20px;'>Thanks for registering!</h2>
		</div>

		<div style='max-width: 600px; margin: 0 auto;'>
			<div style='border: 1px solid #ddd; padding: 20px; text-align: center;'>
				<h1 style='font-size: 24px; margin-bottom: 20px;'>Email Verification</h1>
				<table style='margin: 0 auto;'>
					<tr>
						{"".join([f"<td style='border: 1px solid #ddd; padding: 20px; font-size: 24px;'>{part}</td>" for part in token_parts])}
					</tr>
				</table>
				<p style='font-size: 16px; margin-bottom: 30px;'>Click the card below to verify your email address:</p>
				<a href='{URL}/verify/{token}/{username}' style='text-decoration: none; color: inherit;'>
					<div style='border: 1px solid #ddd; padding: 20px; cursor: pointer;'>
						<p style='font-size: 16px; margin: 0;'>Verify Email</p>
					</div>
				</a>

				<p style='text-align: center; font-size: 16px; margin-top: 30px;'>Or enter the code manually on the page: <a href='{URL}/verify'>{URL}/verify</a></p>
			</div>
		</div>
		"""

		sent = send_email(subject, recipients, body, html)

		if not sent:
			# the account could never be verified, free the username again
			users.delete_unverified(username, token)
			return render_template('register.html', sessions=session, error='There was an error while sending the email.')

		return redirect('/verify')
	else:
		return render_template('register.html', sessions=session)


@login_bp.route('/verify', methods=['GET', 'POST'])
@limiter.limit(VERIFY_LIMIT, methods=['POST'])
def verify_manual():
	"""Handle manual email verification with code entry."""
	if request.method == 'POST':
		token = read_code(request.form)
		username = request.form.get('username', '')

		success = len(token) == 8 and users.verify(token, username)
		if success:
			users.clear_token(username)
			return redirect('/login')
		else:
			return redirect('/verify')
	return render_template('verify.html')


@login_bp.route('/verify/<token>/<user>', methods=['GET'])
@login_bp.route('/verify/<token>/<user>/<email>', methods=['GET'])  # links sent before the email was removed from them
@limiter.limit(VERIFY_LIMIT)
def verify_auto(token, user, email=None):
	"""Handle automatic email verification via link."""
	token = token.strip().upper()
	success = len(token) == 8 and users.verify(token, user)
	if success:
		users.clear_token(user)
		return redirect('/login')
	else:
		return redirect('/verify')


@login_bp.route('/reset', methods=['GET', 'POST'])
@limiter.limit(RESET_LIMIT, methods=['POST'])
def reset():
	"""Handle password reset request."""
	if request.method == 'POST':
		URL = settings.base_url()
		username = request.form['username']
		email = request.form['email']

		# the response is the same whether or not the username and email match, to avoid enumeration
		user = users.by_username(username)

		if user is None or user.banned:
			return redirect('/newpassword')

		email_matches, new_email_hash = passwords.verify_email(user.email, email, user.salt)
		if not email_matches:
			return redirect('/newpassword')

		if new_email_hash:
			users.set_email_hash(user.id, new_email_hash)

		token = generate_code()

		subject = "Reset your password"
		recipients = [email]
		body = f"Click the link to reset your password: {URL}/newpassword"
		token_parts = [token[i:i+2] for i in range(0, len(token), 2)]
		html = f"""
		<div style='max-width: 600px; margin: 30px auto; text-align: center;'>
			<h2 style='font-size: 20px; margin-bottom: 20px;'>You have requested a password reset for you account.</h2>
		</div>

		<div style='max-width: 600px; margin: 0 auto;'>
			<div style='border: 1px solid #ddd; padding: 20px; text-align: center;'>
				<h1 style='font-size: 24px; margin-bottom: 20px;'>Reset Password</h1>
				<table style='margin: 0 auto;'>
					<tr>
						{"".join([f"<td style='border: 1px solid #ddd; padding: 20px; font-size: 24px;'>{part}</td>" for part in token_parts])}
					</tr>
				</table>
				<p style='font-size: 16px; margin-bottom: 30px;'>Click the card below to verify your email address:</p>
				<a href='{URL}/newpassword' style='text-decoration: none; color: inherit;'>
					<div style='border: 1px solid #ddd; padding: 20px; cursor: pointer;'>
						<p style='font-size: 16px; margin: 0;'>Reset Password</p>
					</div>
				</a>

				<p style='text-align: center; font-size: 16px; margin-top: 30px;'>Or enter the code manually on the page: <a href='{URL}/newpassword'>{URL}/newpassword</a></p>
			</div>
		</div>
		"""

		sent = send_email(subject, recipients, body, html)

		if not sent:
			return redirect('/reset#email_error')

		users.set_reset_code(user.username, token)

		return redirect('/newpassword')
	else:
		return render_template('reset.html', sessions=session)


@login_bp.route('/newpassword', methods=['GET', 'POST'])
@limiter.limit(VERIFY_LIMIT, methods=['POST'])
def newpassword():
	"""Handle setting new password after reset."""
	if request.method == 'POST':
		code = read_code(request.form)
		username = request.form.get('username', '')
		email = request.form.get('email', '')
		password = request.form.get('password', '')

		# checked before looking the user up, so the message reveals nothing about the account
		policy_error = passwords.password_policy_error(password, username)
		if policy_error:
			return render_template('newpassword.html', error=policy_error)

		user = users.by_username(username)

		if user is None or user.banned or len(code) != 8:  # if user is banned prohibit the password change
			return redirect('/newpassword')

		if not passwords.verify_email(user.email, email, user.salt)[0]:
			return redirect('/newpassword')

		# reset_password checks the code, its expiry and the number of failed attempts
		if users.reset_password(user.username, passwords.hash_password(password), code):
			return redirect('/login')
		else:
			return redirect('/newpassword')
	
	return render_template('newpassword.html')


@login_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit(LOGIN_LIMIT, methods=['POST'])
def login():
	"""Handle user login."""
	if request.method == 'POST':
		username = request.form['username']
		password = request.form['password']

		user = users.by_username(username)

		if user is None:
			return render_template('invalid.html', redirect_url='/login')

		# accounts imported before the fix had sha512(email + salt) as their password
		if hmac.compare_digest(user.password, user.email):
			return render_template('invalid.html', redirect_url='/login')

		password_matches, new_hash = passwords.verify_password(user.password, password, user.salt)

		if password_matches:
			if not user.password_login_enabled:
				return render_template('error.html',
					error='Password login is disabled for this account. Please use SSO login.'), 403

			if new_hash:
				users.set_password_hash(user.id, new_hash)

			if not user.verified:
				if user.banned:
					return render_template('banned.html', sessions=session)
				return redirect('/verify')

			start_session(user.id, user.username, 'password')
			return redirect('/')
		else:
			return render_template('invalid.html', redirect_url='/login')
	else:
		return render_template('login.html', sessions=session)


@login_bp.route('/logout')
def logout():
	"""Handle user logout."""
	session.clear()
	return redirect('/login')


def safe_next(url, default='/'):
	"""Only local paths are followed after a confirmation (no open redirect)."""
	if not url:
		return default
	from urllib.parse import urlsplit
	parts = urlsplit(url)
	if parts.scheme or parts.netloc or not url.startswith('/') or url.startswith('//') or '\\' in url:
		return default
	return url


@login_bp.route('/reauth', methods=['GET', 'POST'])
@limiter.limit(LOGIN_LIMIT, methods=['POST'])
@login_required
def reauth():
	"""Confirm the identity of the logged-in user again (see auth.recent_login_required)."""
	import sso
	user = users.get(session['user_id'])
	next_url = safe_next(request.values.get('next'))
	options = dict(next=next_url, password_login=user.password_login_enabled and user.password not in ('', '!'),
		sso_login=bool(user.sso_provider) and sso.sso_configured())

	if request.method == 'POST':
		password = request.form.get('password', '')
		if options['password_login'] and passwords.verify_password(user.password, password, user.salt)[0]:
			session['auth_time'] = int(time.time())
			return redirect(next_url)
		return render_template('reauth.html', error='Wrong password.', **options), 403

	return render_template('reauth.html', **options)
