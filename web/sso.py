"""
SSO Authentication Module for CTU FEL OpenID Connect
Handles SSO login, account linking, and callback processing.
"""

import time

from flask import Blueprint, redirect, url_for, session, request, render_template, current_app
from store import users
import settings
from extensions import oauth
from auth import start_session

sso_bp = Blueprint('sso', __name__)


def init_sso(app):
	"""Register the CTU FEL OpenID Connect client (settings from app.config)."""
	oauth.init_app(app)
	oauth.register(
		name='ctu_fel',
		client_id=app.config['OIDC_CLIENT_ID'],
		client_secret=app.config['OIDC_CLIENT_SECRET'],
		server_metadata_url=f"{app.config['OIDC_SERVER_URL']}/realms/fel/.well-known/openid-configuration",
		client_kwargs={
			'scope': 'openid'
		},
		overwrite=True,
	)


def sso_configured():
	return bool(settings.get('OIDC_CLIENT_ID'))


@sso_bp.route('/login')
def sso_login():
	"""Initiate SSO login flow."""
	if not sso_configured():
		return render_template('error.html', error='SSO is not configured'), 500
	
	# Store intended action in session (login vs link)
	session['sso_action'] = request.args.get('action', 'login')
	session['sso_next'] = request.args.get('next')
	
	# Use configured redirect URI (from env var) instead of generating from request
	redirect_uri = settings.get('OIDC_REDIRECT_URI') or url_for('sso.sso_callback', _external=True)
	
	# Redirect to CTU FEL authorization page
	return oauth.ctu_fel.authorize_redirect(redirect_uri)


@sso_bp.route('/callback')
def sso_callback():
	"""Handle SSO callback after authentication."""
	if not sso_configured():
		return render_template('error.html', error='SSO is not configured'), 500
	
	try:
		# Get access token and user info
		token = oauth.ctu_fel.authorize_access_token()
		userinfo = token.get('userinfo')
		
		if not userinfo:
			return render_template('error.html', error='Failed to get user information from SSO'), 400
		
		# Extract claims
		sso_username = userinfo.get('preferred_username')
		given_name = userinfo.get('given_name', '')
		family_name = userinfo.get('family_name', '')
		full_name = userinfo.get('name', f"{given_name} {family_name}".strip())
		
		if not sso_username:
			return render_template('error.html', error='SSO did not provide username'), 400
		
		# Get intended action
		action = session.pop('sso_action', 'login')
		
		if action == 'reauth':
			return _handle_sso_reauth(sso_username)
		if action == 'link':
			# User is linking SSO to existing account
			return _handle_sso_link(sso_username, full_name)
		else:
			# User is logging in with SSO
			return _handle_sso_login(sso_username, full_name, given_name, family_name)
	
	except Exception as e:
		current_app.logger.exception("SSO callback error")
		return render_template('error.html', error='SSO authentication failed, please try again.'), 500


def _handle_sso_login(sso_username, full_name, given_name, family_name):
	"""Handle SSO login - either login existing account, show selector, or show error."""
	# Check if accounts with this SSO exist
	accounts = users.by_sso('ctu_fel', sso_username)

	if not accounts:
		# No account linked to this SSO
		# Store SSO info temporarily for potential account creation/linking
		session['sso_temp'] = {
			'username': sso_username,
			'full_name': full_name,
			'given_name': given_name,
			'family_name': family_name,
			'provider': 'ctu_fel'
		}
		return redirect(url_for('sso.sso_not_linked'))
	
	elif len(accounts) == 1:
		# Single account found - log in directly
		user = accounts[0]

		if not user.verified:
			return render_template('error.html', error='Your account is not verified'), 403

		start_session(user.id, user.username, 'sso')
		return redirect('/')
	
	else:
		# Multiple accounts found - show selector
		session['sso_accounts'] = {
			'sso_username': sso_username,
			'full_name': full_name,
			'accounts': [
				{
					'id': str(user.id),
					'username': user.username,
					'display_name': user.display_name,
					'organization': user.organization,
					'group': user.group,
					'verified': user.verified,
					'can_submit': user.can_submit
				}
				for user in accounts
			]
		}
		return redirect(url_for('sso.sso_account_selector'))


def _handle_sso_reauth(sso_username):
	"""Confirm the identity of the logged-in user with the SSO account linked to it."""
	from login import safe_next
	next_url = safe_next(session.pop('sso_next', None))
	user = users.get(session.get('user_id')) if 'logged_in' in session else None
	if user is None or user.sso_provider != 'ctu_fel' or user.sso_identifier != sso_username:
		return render_template('error.html', error='This SSO account is not linked to your account.'), 403
	session['auth_time'] = int(time.time())
	return redirect(next_url)


def _handle_sso_link(sso_username, full_name):
	"""Handle linking SSO to currently logged-in account."""
	# User must be logged in to link
	if 'logged_in' not in session or 'user_id' not in session:
		return redirect(url_for('login.login'))
	
	user_id = session['user_id']
	
	# Link SSO to current account (allows multiple accounts per SSO)
	success = users.link_sso(user_id, 'ctu_fel', sso_username, full_name)
	
	if success:
		return redirect(url_for('profile.profile', sso_linked=True))
	else:
		return render_template('error.html', 
			error='Failed to link SSO account. Your account may already have SSO linked.'), 500


@sso_bp.route('/not-linked')
def sso_not_linked():
	"""Show page when SSO user doesn't have linked account."""
	sso_info = session.get('sso_temp')
	
	if not sso_info:
		return redirect(url_for('login.login'))
	
	return render_template('sso_not_linked.html', 
						 sso_username=sso_info['username'],
						 sessions=session)


@sso_bp.route('/account-selector')
def sso_account_selector():
	"""Show account selector when multiple accounts are linked to SSO."""
	accounts_data = session.get('sso_accounts')
	
	if not accounts_data:
		return redirect(url_for('login.login'))
	
	return render_template('sso_account_selector.html', 
						 sso_username=accounts_data['sso_username'],
						 accounts=accounts_data['accounts'],
						 sessions=session)


@sso_bp.route('/select-account/<user_id:user_id>', methods=['POST'])
def sso_select_account(user_id):
	"""Select an account from the account selector."""
	accounts_data = session.get('sso_accounts')
	
	if not accounts_data:
		return redirect(url_for('login.login'))
	
	# Verify the user_id is in the list of accounts
	selected_account = None
	for account in accounts_data['accounts']:
		if account['id'] == user_id:
			selected_account = account
			break
	
	if not selected_account:
		return render_template('error.html', error='Invalid account selection'), 400
	
	if not selected_account['verified']:
		return render_template('error.html', error='Selected account is not verified'), 403
	
	# also drops the temporary SSO data (sso_accounts)
	start_session(user_id, selected_account['username'], 'sso')
	return redirect('/')


@sso_bp.route('/unlink', methods=['POST'])
def sso_unlink():
	"""Unlink SSO from currently logged-in account."""
	if 'logged_in' not in session or 'user_id' not in session:
		return redirect(url_for('login.login'))
	
	user_id = session['user_id']
	
	# an SSO-only account would be locked out
	user = users.get(user_id)
	if user is not None and not user.password_login_enabled:
		return render_template('error.html',
			error='Cannot unlink SSO: password login is disabled. Enable password login first.'), 400

	success = users.unlink_sso(user_id)
	
	if success:
		return redirect(url_for('profile.profile', sso_unlinked=True))
	else:
		return render_template('error.html', error='Failed to unlink SSO'), 500
