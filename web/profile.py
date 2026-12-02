from flask import Blueprint, render_template, request, redirect, session, current_app, jsonify
from auth import login_required
from store import users
import json
import secrets
from datetime import datetime, timedelta, timezone

profile_bp = Blueprint('profile', __name__, url_prefix='/profile')


def get_allowed_privacy_levels(user):
	has_group = bool(user.group and user.group.strip())
	has_org = bool(user.organization and user.organization.strip())
	
	if has_group and has_org:
		#both group and org - can use PUBLIC, STUDY_GROUP, or ORG (cannot use PRIVATE)
		return [0, 1, 2]
	elif has_group:
		#study group only - can use PUBLIC or STUDY_GROUP (cannot use PRIVATE or ORG)
		return [0, 2]
	elif has_org:
		#org only - can use PUBLIC or ORG (cannot use PRIVATE or STUDY_GROUP)
		return [0, 1]
	else:
		#no affiliation - can use PRIVATE and PUBLIC (cannot use STUDY_GROUP or ORG)
		return [0, 3]


def may(user, permission):
	"""Per-user permissions set by administrators (can_change_display_name, can_access_api_keys)."""
	return user is not None and user.setting(permission, True) is not False


@profile_bp.route('/')
@login_required
def profile():
	"""Display user profile."""
	userid = session['user_id']

	user = users.get(userid)

	user_theme = user.setting('editor_theme') or 'default'

	sso_status = {
		'provider': user.sso_provider,
		'identifier': user.sso_identifier,
		'linked_at': user.sso_linked_at,
		'password_login_enabled': user.password_login_enabled,
	}

	# Get allowed privacy levels based on user's group/org membership
	allowed_privacy = get_allowed_privacy_levels(user)

	can_change_display_name = may(user, 'can_change_display_name')
	can_access_api_keys = may(user, 'can_access_api_keys')

	# Check for SSO-related flash messages
	sso_linked = request.args.get('sso_linked')
	sso_unlinked = request.args.get('sso_unlinked')

	return render_template('profile.html', sessions=session, user=user, user_theme=user_theme, 
		allowed_privacy=allowed_privacy, can_change_display_name=can_change_display_name, 
		can_access_api_keys=can_access_api_keys, sso_status=sso_status,
		sso_linked=sso_linked, sso_unlinked=sso_unlinked)


@profile_bp.route('/org/<string:country>/<string:org>', methods=['POST'])
@login_required
def change_org(country, org):
	"""Change user's organization and country."""
	userid = session['user_id']

	organizations = None

	with current_app.open_resource('static/organizations.json') as f:
		organizations = json.load(f)

	if not any(o['name'] == org and o['country'] == country for o in organizations):
		return render_template('400.html'), 400

	users.set_fields(userid, country=country, organization=org)

	return redirect('/profile')


@profile_bp.route('/displayname/<string:displayname>', methods=['POST'])
@profile_bp.route('/displayname/', defaults={'displayname': ''}, methods=['POST'])
@login_required
def change_displayname(displayname):
	"""Change user's display name."""
	userid = session['user_id']
	
	if not may(users.get(userid), 'can_change_display_name'):
		return render_template('403.html'), 403
	
	# Empty string means delete display name
	if displayname:
		displayname = displayname[:32]
	else:
		displayname = None
	
	users.set_fields(userid, display_name=displayname)

	return redirect('/profile')


@profile_bp.route('/privacy/<int:visibility>', methods=['POST'])
@login_required
def change_privacy(visibility):
	"""Change user's privacy/visibility settings."""
	userid = session['user_id']
	
	# Check if visibility is in range 0-3
	if visibility < 0 or visibility > 3:
		return render_template('400.html'), 400
	
	# Get user info to check allowed privacy levels
	allowed_privacy = get_allowed_privacy_levels(users.get(userid))
	
	# Check if the requested visibility is allowed for this user
	if visibility not in allowed_privacy:
		return render_template('403.html'), 403

	users.set_fields(userid, visibility=visibility)

	return redirect('/profile')


@profile_bp.route('/api-key', methods=['GET'])
@login_required
def api_key(new_api_key=None):
	"""Display user's API key management page. A newly generated key is shown only this once."""
	userid = session['user_id']
	
	user = users.get(userid)
	if not may(user, 'can_access_api_keys'):
		return render_template('403.html'), 403

	# only the digest of the key is stored, it tells whether a key exists
	api_key_expiry = user.user_api_key_expiry
	is_expired = api_key_expiry is not None and datetime.now(timezone.utc) > api_key_expiry

	return render_template('profile_apikey.html',
		sessions=session,
		user=user,
		api_key=user.user_api_key,
		api_key_expiry=api_key_expiry,
		is_expired=is_expired,
		new_api_key=new_api_key)


@profile_bp.route('/api-key/generate', methods=['POST'])
@login_required
def generate_api_key():
	"""Generate a new API key for the user."""
	userid = session['user_id']
	if not may(users.get(userid), 'can_access_api_keys'):
		return render_template('403.html'), 403

	# Generate a secure random API key (64 characters), valid for 30 days
	new_api_key = secrets.token_urlsafe(48)
	users.set_api_key(userid, new_api_key, datetime.now(timezone.utc) + timedelta(days=30))

	# only the hash is stored, the plaintext key is shown only in this response
	return api_key(new_api_key=new_api_key)


@profile_bp.route('/api-key/revoke', methods=['POST'])
@login_required
def revoke_api_key():
	"""Revoke the user's API key."""
	users.revoke_api_key(session['user_id'])
	return redirect('/profile/api-key')


@profile_bp.route('/logout-all', methods=['POST'])
@login_required
def logout_all():
	"""End every session of the user, on all devices (e.g. after logging in on a shared lab computer)."""
	users.bump_session_version(session['user_id'])
	session.clear()
	return redirect('/login')


@profile_bp.route('/theme/<theme_name>', methods=['POST'])
@login_required
def save_theme(theme_name):
	"""Save user's preferred editor theme."""
	userid = session['user_id']
	
	valid_themes = ['default', 'monokai', 'dracula', 'material', 'material-darker', 'solarized', 'nord', 'gruvbox-dark', 'twilight', 'ambiance', 'vitesse-dark']
	
	if theme_name not in valid_themes:
		return jsonify({'error': 'Invalid theme'}), 400
	
	if users.set_setting(userid, 'editor_theme', theme_name):
		return jsonify({'success': True, 'theme': theme_name}), 200
	else:
		return jsonify({'error': 'Failed to save theme'}), 500




