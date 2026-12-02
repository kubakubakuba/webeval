"""User accounts: registration, verification and reset codes, sessions, profile, SSO, API keys."""

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from webeval_common import database
from webeval_common.models import User

RESET_CODE_VALIDITY = timedelta(minutes=30)
RESET_CODE_MAX_ATTEMPTS = 5

# columns an administrator or the user may change through set_fields()
EDITABLE = {"display_name", "country", "organization", "group", "visibility", "can_submit",
	"password_login_enabled", "hidden_from_scoreboard"}


def valid_id(user_id) -> Optional[str]:
	"""The user id as a lowercase UUID string, None when it is not one (never a database error)."""
	try:
		return str(uuid.UUID(str(user_id)))
	except (TypeError, ValueError, AttributeError):
		return None


def get(user_id) -> Optional[User]:
	user_id = valid_id(user_id) if user_id else None
	if user_id is None:
		return None
	with database.transaction() as s:
		return s.get(User, user_id)


def by_username(username) -> Optional[User]:
	with database.transaction() as s:
		return s.scalar(select(User).where(User.username == username))


def id_by_username(username) -> Optional[str]:
	with database.transaction() as s:
		return s.scalar(select(User.id).where(User.username == username))


def is_admin(user_id) -> bool:
	user_id = valid_id(user_id) if user_id else None
	if user_id is None:
		return False
	with database.transaction() as s:
		return bool(s.scalar(select(User.admin).where(User.id == user_id)))


def all_users() -> list[User]:
	with database.transaction() as s:
		return list(s.scalars(select(User).order_by(User.username)))


def display_names() -> dict:
	"""username -> display name (None when not set)."""
	with database.transaction() as s:
		return dict(s.execute(select(User.username, User.display_name)).all())


def groups() -> list[str]:
	with database.transaction() as s:
		return list(s.scalars(select(User.group).distinct()
			.where(User.group.is_not(None), User.group != "").order_by(User.group)))


def organizations() -> list[tuple[str, str]]:
	"""(organization, country) pairs."""
	with database.transaction() as s:
		return [tuple(r) for r in s.execute(select(User.organization, User.country).distinct()
			.where(User.organization.is_not(None), User.organization != "", User.country.is_not(None))
			.order_by(User.organization, User.country))]


def set_fields(user_id, **fields):
	unknown = set(fields) - EDITABLE
	if unknown:
		raise ValueError(f"not editable: {', '.join(sorted(unknown))}")
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id)).values(**fields))


# --- registration, verification, password reset ------------------------------------------------

def register(username, password_hash, email_hash, token) -> bool:
	"""Create an unverified account; False when the username is taken."""
	try:
		with database.transaction() as s:
			if s.scalar(select(User.id).where(User.username == username)):
				return False
			s.add(User(username=username, password=password_hash, email=email_hash, salt="", token=token))
		return True
	except IntegrityError:
		return False


def verify(token, username) -> bool:
	"""Verify an account with its registration code. A banned account is never verified again."""
	with database.transaction() as s:
		done = s.execute(update(User).where(User.username == username, User.token == token,
			User.token != User.BANNED_TOKEN).values(verified=True))
		return done.rowcount > 0


def clear_token(username):
	with database.transaction() as s:
		s.execute(update(User).where(User.username == username, User.token.is_distinct_from(User.BANNED_TOKEN))
			.values(token=None, token_expires_at=None, token_attempts=0))


def delete_unverified(username, token):
	"""Remove an account whose registration could not be completed (verification email not sent)."""
	with database.transaction() as s:
		s.execute(delete(User).where(User.username == username, User.token == token, User.verified.is_(False)))


def set_reset_code(username, code):
	with database.transaction() as s:
		s.execute(update(User).where(User.username == username)
			.values(token=code, token_expires_at=func.now() + RESET_CODE_VALIDITY, token_attempts=0))


def reset_password(username, password_hash, code) -> bool:
	"""Set a new password if code is the user's unexpired reset code; failed attempts are counted.
	All sessions of the user end."""
	with database.transaction() as s:
		# only reset codes have an expiry, registration codes cannot reset a password
		done = s.execute(update(User).where(User.username == username, User.token == code,
				User.token_expires_at > func.now(), User.token_attempts < RESET_CODE_MAX_ATTEMPTS)
			.values(password=password_hash, token=None, token_expires_at=None, token_attempts=0,
				session_version=User.session_version + 1))
		if done.rowcount:
			return True
		s.execute(update(User).where(User.username == username, User.token_expires_at.is_not(None))
			.values(token_attempts=User.token_attempts + 1))
		return False


def set_password_hash(user_id, password_hash):
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id)).values(password=password_hash))


def set_email_hash(user_id, email_hash):
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id)).values(email=email_hash))


# --- sessions and bans -------------------------------------------------------------------------

def session_state(user_id) -> Optional[tuple[int, bool, bool]]:
	"""(session_version, verified, banned), None if the user does not exist."""
	user_id = valid_id(user_id)
	if user_id is None:
		return None
	with database.transaction() as s:
		user = s.get(User, user_id)
		return (user.session_version, user.verified, user.banned) if user else None


def bump_session_version(user_id):
	"""End every existing session of the user."""
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id)).values(session_version=User.session_version + 1))


def ban(user_id):
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id)).values(verified=False, token=User.BANNED_TOKEN,
			session_version=User.session_version + 1))


def unban(user_id):
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id), User.token == User.BANNED_TOKEN)
			.values(verified=True, token=None))


# --- per-user settings (JSON) ------------------------------------------------------------------

def setting(user_id, key, default=None):
	user = get(user_id)
	return user.setting(key, default) if user else default


def set_setting(user_id, key, value):
	with database.transaction() as s:
		user = s.get(User, str(user_id), with_for_update=True)
		if user is None:
			return False
		user.settings = {**(user.settings or {}), key: value}
		return True


# --- personal API keys -------------------------------------------------------------------------

def hash_api_key(api_key) -> str:
	"""API keys are stored as sha256 hex digests (they are random, a fast hash is enough)."""
	return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def set_api_key(user_id, api_key, expires_at):
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id))
			.values(user_api_key=hash_api_key(api_key), user_api_key_expiry=expires_at))


def revoke_api_key(user_id):
	with database.transaction() as s:
		s.execute(update(User).where(User.id == str(user_id)).values(user_api_key=None, user_api_key_expiry=None))


def by_api_key(api_key) -> Optional[User]:
	"""The owner of a valid, unexpired personal API key."""
	with database.transaction() as s:
		return s.scalar(select(User).where(User.user_api_key == hash_api_key(api_key),
			User.user_api_key_expiry > func.now()))


# --- SSO ---------------------------------------------------------------------------------------

def by_sso(provider, identifier) -> list[User]:
	"""All accounts linked to an SSO identity (one person may have several)."""
	with database.transaction() as s:
		return list(s.scalars(select(User).where(User.sso_provider == provider, User.sso_identifier == identifier)
			.order_by(User.username)))


def link_sso(user_id, provider, identifier, display_name=None) -> bool:
	"""Link an SSO identity to an account that has none yet."""
	with database.transaction() as s:
		user = s.get(User, str(user_id), with_for_update=True)
		if user is None or user.sso_provider:
			return False
		user.sso_provider = provider
		user.sso_identifier = identifier
		user.sso_linked_at = datetime.now(timezone.utc)
		if display_name and not user.display_name:
			user.display_name = display_name
		return True


def unlink_sso(user_id) -> bool:
	with database.transaction() as s:
		done = s.execute(update(User).where(User.id == str(user_id))
			.values(sso_provider=None, sso_identifier=None, sso_linked_at=None))
		return done.rowcount > 0
