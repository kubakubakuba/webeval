"""CSRF, state-changing routes, security headers, rate limits, admin access."""

import pytest

from helpers import DEFAULT_PASSWORD, create_user, csrf_token, is_logged_in, login, post

pytestmark = pytest.mark.db

# every state-changing admin / profile route (with sample arguments)
STATE_CHANGING = [
	"/admin/ban/00000000-0000-0000-0000-000000000000/",
	"/admin/unban/00000000-0000-0000-0000-000000000000/",
	"/admin/filter/00000000-0000-0000-0000-000000000000/",
	"/admin/unfilter/00000000-0000-0000-0000-000000000000/",
	"/admin/toggle/submit/",
	"/admin/reorder/1,2/",
	"/admin/rename/1/x",
	"/admin/repath/1/x",
	"/admin/available/1/0",
	"/admin/new/x.toml/",
	"/admin/resetorg/00000000-0000-0000-0000-000000000000/",
	"/admin/setgroup/00000000-0000-0000-0000-000000000000/g/",
	"/admin/togglesubmit/00000000-0000-0000-0000-000000000000/0/",
	"/admin/resetresults/00000000-0000-0000-0000-000000000000/",
	"/admin/reevaluate/1/00000000-0000-0000-0000-000000000000/1",
	"/admin/apikeys/create",
	"/admin/apikeys/delete/1",
	"/profile/displayname/x",
	"/profile/privacy/0",
	"/profile/api-key/generate",
	"/profile/api-key/revoke",
	"/profile/logout-all",
	"/sso/select-account/00000000-0000-0000-0000-000000000000",
]


@pytest.fixture
def admin(client):
	create_user("admin", admin=True)
	login(client, "admin")
	return client


@pytest.mark.parametrize("path", STATE_CHANGING)
def test_state_changing_routes_refuse_get(admin, path):
	assert admin.get(path).status_code == 405


@pytest.mark.parametrize("path", [p for p in STATE_CHANGING if p.startswith("/admin")])
def test_admin_actions_require_csrf_token(admin, path):
	assert admin.post(path).status_code == 400


def test_admin_pages_forbidden_for_students(client):
	create_user("student")
	login(client, "student")
	for path in ("/admin/", "/admin/users", "/admin/apikeys"):
		assert client.get(path).status_code == 403
	assert post(client, "/admin/toggle/submit/", page="/").status_code == 403


def test_security_headers(client):
	response = client.get("/login")
	assert response.headers["X-Frame-Options"] == "DENY"
	assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
	assert response.headers["X-Content-Type-Options"] == "nosniff"
	assert response.headers["Referrer-Policy"] == "same-origin"
	assert "Strict-Transport-Security" not in response.headers	# HTTP in tests
	assert client.get("/static/csrf.js").headers["X-Content-Type-Options"] == "nosniff"


def test_session_cookie_flags(client):
	create_user("alice")
	response = login(client, "alice")
	cookie = response.headers["Set-Cookie"]
	assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_login_rate_limit(app, data_dirs):
	from app import create_app
	from ratelimit import limiter

	limited = create_app(dict(app.config, RATELIMIT_ENABLED=True, RATELIMIT_STORAGE_URI="memory://"))
	client = limited.test_client()
	try:
		token = csrf_token(client)
		statuses = [client.post("/login", data={"username": "x", "password": "y", "csrf_token": token}).status_code
			for _ in range(11)]
		assert statuses[:10] == [200] * 10 and statuses[10] == 429
	finally:
		limiter.reset()
		limiter.enabled = False


def test_sso_routes_without_configuration(client):
	assert client.get("/sso/login").status_code == 500


@pytest.mark.db
def test_rate_limits_are_shared_by_all_workers(db_url):
	"""Two storage instances (two gunicorn workers) count the same hits."""
	import time
	from limits import RateLimitItemPerMinute
	from limits.strategies import FixedWindowRateLimiter
	from limits.storage import storage_from_string
	worker1 = FixedWindowRateLimiter(storage_from_string("webeval-postgres://"))
	worker2 = FixedWindowRateLimiter(storage_from_string("webeval-postgres://"))
	limit = RateLimitItemPerMinute(3)
	assert worker1.hit(limit, "login", "1.2.3.4") and worker2.hit(limit, "login", "1.2.3.4")
	assert worker1.hit(limit, "login", "1.2.3.4")
	assert not worker2.hit(limit, "login", "1.2.3.4")	# the 4th hit, counted across both
	assert worker2.hit(limit, "login", "5.6.7.8")		# other clients are not affected
	assert worker1.get_window_stats(limit, "login", "1.2.3.4").remaining == 0
	assert worker1.get_window_stats(limit, "login", "1.2.3.4").reset_time > time.time()

	# an expired window starts again
	worker1.storage.incr("short", 1)
	from helpers import sql
	sql("UPDATE rate_limits SET expires_at = now() - interval '1 second' WHERE key = 'short'")
	assert worker1.storage.get("short") == 0 and worker1.storage.incr("short", 60) == 1
	worker1.storage.clear("short")
	assert worker1.storage.get("short") == 0 and worker1.storage.check()
