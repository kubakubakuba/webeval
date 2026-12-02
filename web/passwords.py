"""Password and email hashing (Argon2id).

Stored formats in users.password / users.email:
	$argon2id$...                 argon2id(value), the salt is part of the hash string
	legacy$$argon2id$...          argon2id(sha512(value + salt)), old hashes wrapped by
	                              scripts/migrate_password_hashes.py, upgraded on next use
	<128 hex chars>               old sha512(value + salt), before the migration has run
	'' or '!...'                  no password login possible
"""

import hmac
import re
from hashlib import sha512
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

ph = PasswordHasher()

LEGACY_PREFIX = "legacy$"
SHA512_HEX = re.compile(r'^[0-9a-f]{128}$')


MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_BYTES = 1024


def password_policy_error(password, username=''):
	"""Reason why a new password is not acceptable, None when it is. Applies to new passwords only."""
	if len(password) < MIN_PASSWORD_LENGTH:
		return f'Password must be at least {MIN_PASSWORD_LENGTH} characters long.'
	if len(password.encode()) > MAX_PASSWORD_BYTES:
		return 'Password is too long.'
	if username and password.strip().lower() == username.strip().lower():
		return 'Password must differ from the username.'
	return None


def legacy_sha512(value, salt):
	return sha512((value + salt).encode()).hexdigest()


def normalize_email(email):
	return email.strip().lower()


def hash_password(password):
	return ph.hash(password)


def hash_email(email):
	return ph.hash(normalize_email(email))


def _argon2_matches(stored, value):
	try:
		return ph.verify(stored, value)
	except (VerificationError, InvalidHashError):
		return False


def _verify(stored, value, legacy_value, salt):
	"""Check value against a stored hash.

	Returns (matches, new_hash): new_hash is set when the stored hash should be replaced
	by a current argon2id hash of value."""
	if not stored or stored.startswith('!'):
		return (False, None)

	if stored.startswith(LEGACY_PREFIX):
		if _argon2_matches(stored[len(LEGACY_PREFIX):], legacy_sha512(legacy_value, salt or '')):
			return (True, ph.hash(value))
		return (False, None)

	if stored.startswith('$argon2'):
		if _argon2_matches(stored, value):
			return (True, ph.hash(value) if ph.check_needs_rehash(stored) else None)
		return (False, None)

	if SHA512_HEX.match(stored) and salt:
		if hmac.compare_digest(stored, legacy_sha512(legacy_value, salt)):
			return (True, ph.hash(value))

	return (False, None)


def verify_password(stored, password, salt):
	return _verify(stored, password, password, salt)


def verify_email(stored, email, salt):
	# legacy hashes were made from the email exactly as typed, new ones from the normalized form
	return _verify(stored, normalize_email(email), email, salt)
