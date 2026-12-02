"""Server-side revocation of the (cookie based) sessions."""

import pytest

from helpers import create_user, is_logged_in, login, post, sql, sql_value

pytestmark = pytest.mark.db


def session_cookie(app, data):
	"""A validly signed session cookie with arbitrary content."""
	return app.session_interface.get_signing_serializer(app).dumps(data)


def test_logout_everywhere(client, make_client):
	create_user("alice")
	login(client, "alice")
	other_device = make_client()
	login(other_device, "alice")

	response = post(client, "/profile/logout-all", page="/profile/")
	assert response.headers["Location"].endswith("/login")
	assert not is_logged_in(client) and not is_logged_in(other_device)

	login(client, "alice")
	assert is_logged_in(client)


def test_plain_logout_keeps_other_sessions(client, make_client):
	create_user("alice")
	login(client, "alice")
	other_device = make_client()
	login(other_device, "alice")
	other_device.get("/logout")
	assert is_logged_in(client)


def test_ban_ends_sessions_immediately(client, make_client):
	user_id = create_user("alice")
	create_user("admin", admin=True)
	login(client, "alice")
	admin = make_client()
	login(admin, "admin")

	post(admin, f"/admin/ban/{user_id}/", page="/admin/users")
	assert not is_logged_in(client)
	assert "/logout" not in client.get("/").get_data(as_text=True)

	# unbanning does not revive the old session
	post(admin, f"/admin/unban/{user_id}/", page="/admin/users")
	assert not is_logged_in(client)


def test_session_without_version_is_dropped(app, client):
	user_id = create_user("alice")
	client.set_cookie("session", session_cookie(app, {"logged_in": True, "user_id": user_id, "username": "alice"}))
	assert not is_logged_in(client)

	version = sql_value("SELECT session_version FROM users WHERE id = :id", id=user_id)
	client.set_cookie("session", session_cookie(app, {"logged_in": True, "user_id": user_id, "username": "alice",
		"session_version": version}))
	assert is_logged_in(client)


def test_deleted_user_session_is_dropped(client):
	user_id = create_user("alice")
	login(client, "alice")
	sql("DELETE FROM users WHERE id = :id", id=user_id)
	assert not is_logged_in(client)


def test_login_starts_a_clean_session(app, client):
	create_user("alice")
	client.set_cookie("session", session_cookie(app, {"sso_accounts": {"accounts": []}, "leftover": 1}))
	login(client, "alice")
	with client.session_transaction() as s:
		assert "leftover" not in s and "sso_accounts" not in s
		assert s["username"] == "alice"
