"""Registration, verification, login and password reset."""

from hashlib import sha512

import pytest

import passwords
from extensions import mail
from helpers import (DEFAULT_PASSWORD, code_from_mail, code_parts, create_user, is_logged_in, login, post,
	sql, sql_value)

pytestmark = pytest.mark.db


def test_anonymous_user_is_redirected_to_login(client):
	response = client.get("/profile/")
	assert response.status_code == 302 and response.headers["Location"].endswith("/login")


def test_login_and_logout(client):
	create_user("alice")
	response = login(client, "alice")
	assert response.status_code == 302 and response.headers["Location"] == "/"
	assert is_logged_in(client)
	client.get("/logout")
	assert not is_logged_in(client)


@pytest.mark.parametrize("username, password", [("alice", "wrong-password"), ("nobody", DEFAULT_PASSWORD)])
def test_login_rejected(client, username, password):
	create_user("alice")
	response = login(client, username, password)
	assert response.status_code == 200 and not is_logged_in(client)


def test_login_without_csrf_token_rejected(client):
	create_user("alice")
	response = client.post("/login", data={"username": "alice", "password": DEFAULT_PASSWORD})
	assert response.status_code == 400 and not is_logged_in(client)


def test_legacy_sha512_password_is_upgraded_on_login(client):
	legacy = sha512((DEFAULT_PASSWORD + "salt").encode()).hexdigest()
	create_user("old", password=None, salt="salt")
	sql("UPDATE users SET password = :pw WHERE username = 'old'", pw=passwords.LEGACY_PREFIX + passwords.ph.hash(legacy))

	login(client, "old")
	assert is_logged_in(client)
	assert sql_value("SELECT password FROM users WHERE username = 'old'").startswith("$argon2id$")


def test_imported_account_cannot_use_email_as_password(client):
	"""CSV imported accounts had password == email hash; logging in with the email must fail."""
	create_user("imported", salt="s")
	email_hash = sha512(("imported@example.com" + "s").encode()).hexdigest()
	sql("UPDATE users SET password = :h, email = :h WHERE username = 'imported'", h=email_hash)
	login(client, "imported", "imported@example.com")
	assert not is_logged_in(client)


def test_password_login_disabled_for_sso_only_account(client):
	create_user("ssoonly", password_login_enabled=False)
	response = login(client, "ssoonly")
	assert response.status_code == 403 and not is_logged_in(client)


def test_unverified_account_must_verify_first(client):
	create_user("fresh", verified=False)
	response = login(client, "fresh")
	assert response.headers["Location"] == "/verify" and not is_logged_in(client)


def register(client, username, password="a-good-password", email="new@example.com"):
	return post(client, "/register", {"username": username, "password": password, "email": email}, page="/register")


def test_registration_and_email_verification(client):
	with mail.record_messages() as outbox:
		response = register(client, "newbie")
	assert response.headers["Location"] == "/verify"
	assert len(outbox) == 1 and outbox[0].recipients == ["new@example.com"]
	assert "new@example.com" not in str(sql("SELECT * FROM users"))	# only the hash is stored

	code = code_from_mail(outbox[0])
	response = post(client, "/verify", dict(username="newbie", **code_parts(code)), page="/verify")
	assert response.headers["Location"] == "/login"

	login(client, "newbie", "a-good-password")
	assert is_logged_in(client)


def test_verification_link(client):
	with mail.record_messages() as outbox:
		register(client, "linkuser")
	code = code_from_mail(outbox[0])
	assert client.get(f"/verify/{code}/linkuser").headers["Location"] == "/login"
	assert sql_value("SELECT verified FROM users WHERE username = 'linkuser'") is True


def test_registration_rejects_short_password(client):
	with mail.record_messages() as outbox:
		response = register(client, "shorty", password="short")
	assert "at least 10 characters" in response.get_data(as_text=True)
	assert outbox == [] and sql_value("SELECT count(*) FROM users") == 0


def test_taken_username_sends_no_email(client):
	create_user("taken")
	with mail.record_messages() as outbox:
		response = register(client, "taken")
	assert "already taken" in response.get_data(as_text=True) and outbox == []


def test_failed_email_frees_the_username(client, monkeypatch):
	def fail(message):
		raise OSError("smtp down")
	monkeypatch.setattr(mail, "send", fail)
	response = register(client, "unlucky")
	assert "sending the email" in response.get_data(as_text=True)
	assert sql_value("SELECT count(*) FROM users WHERE username = 'unlucky'") == 0


def test_banned_user_cannot_verify_again(client):
	create_user("banned", verified=False, token="_banned_")
	post(client, "/verify", dict(username="banned", **code_parts("_banned_".upper())), page="/verify")
	assert sql_value("SELECT verified FROM users WHERE username = 'banned'") is False


def request_reset(client, username="alice", email="alice@example.com"):
	with mail.record_messages() as outbox:
		response = post(client, "/reset", {"username": username, "email": email}, page="/reset")
	return response, outbox


def set_new_password(client, code, password="brand-new-pass", username="alice", email="alice@example.com"):
	return post(client, "/newpassword", dict(username=username, email=email, password=password, **code_parts(code)),
		page="/newpassword")


def test_password_reset(client, make_client):
	create_user("alice")
	other_device = make_client()
	login(other_device, "alice")

	response, outbox = request_reset(client)
	assert response.headers["Location"] == "/newpassword" and len(outbox) == 1

	response = set_new_password(client, code_from_mail(outbox[0]))
	assert response.headers["Location"] == "/login"

	login(client, "alice", "brand-new-pass")
	assert is_logged_in(client)
	# a reset ends every existing session
	assert not is_logged_in(other_device)


def test_reset_reveals_nothing_about_accounts(client):
	create_user("alice")
	wrong_email, outbox1 = request_reset(client, email="other@example.com")
	no_user, outbox2 = request_reset(client, username="nobody")
	assert wrong_email.headers["Location"] == no_user.headers["Location"] == "/newpassword"
	assert outbox1 == outbox2 == []


def test_reset_code_attempts_are_limited(client):
	create_user("alice")
	_, outbox = request_reset(client)
	code = code_from_mail(outbox[0])
	for _ in range(5):
		set_new_password(client, "WRONG123")
	set_new_password(client, code)
	login(client, "alice", "brand-new-pass")
	assert not is_logged_in(client)


def test_reset_code_expires(client):
	create_user("alice")
	_, outbox = request_reset(client)
	sql("UPDATE users SET token_expires_at = now() - interval '1 minute' WHERE username = 'alice'")
	set_new_password(client, code_from_mail(outbox[0]))
	login(client, "alice", "brand-new-pass")
	assert not is_logged_in(client)


def test_registration_code_cannot_reset_password(client):
	create_user("alice", verified=False, token="ABCD1234")
	set_new_password(client, "ABCD1234")
	assert sql_value("SELECT password FROM users WHERE username = 'alice'").startswith("$argon2id$")
	login(client, "alice", "brand-new-pass")
	assert not is_logged_in(client)


def test_new_password_policy(client):
	response = set_new_password(client, "ABCD1234", password="short", username="nobody")
	assert "at least 10 characters" in response.get_data(as_text=True)
