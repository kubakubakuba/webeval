"""Password and email hashing (web/passwords.py)."""

from hashlib import sha512

import passwords


def test_new_password_roundtrip():
	stored = passwords.hash_password("secret-password-1")
	assert stored.startswith("$argon2id$")
	assert passwords.verify_password(stored, "secret-password-1", "") == (True, None)
	assert passwords.verify_password(stored, "wrong", "")[0] is False


def test_email_is_normalized():
	stored = passwords.hash_email("Student@Example.com ")
	assert passwords.verify_email(stored, "student@example.com", "")[0]


def test_bare_sha512_is_accepted_and_upgraded():
	stored = sha512(("old-pass" + "salt1").encode()).hexdigest()
	ok, new_hash = passwords.verify_password(stored, "old-pass", "salt1")
	assert ok and new_hash.startswith("$argon2id$")
	assert passwords.verify_password(new_hash, "old-pass", "")[0]


def test_wrapped_legacy_hash_is_accepted_and_upgraded():
	legacy = sha512(("old-pass" + "salt1").encode()).hexdigest()
	stored = passwords.LEGACY_PREFIX + passwords.ph.hash(legacy)
	ok, new_hash = passwords.verify_password(stored, "old-pass", "salt1")
	assert ok and new_hash.startswith("$argon2id$")
	assert passwords.verify_password(stored, "other", "salt1") == (False, None)


def test_unusable_passwords_never_match():
	for stored in ("", "!", "!locked"):
		assert passwords.verify_password(stored, "", "")[0] is False
		assert passwords.verify_password(stored, "anything", "")[0] is False


def test_password_policy():
	assert passwords.password_policy_error("short", "user")
	assert passwords.password_policy_error("x" * 2000, "user")
	assert passwords.password_policy_error("longusername", "LongUserName")
	assert passwords.password_policy_error("a-good-password", "user") is None
