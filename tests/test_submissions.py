"""The admission policy on every submission path: browser, user API, admin API (git: test_git_webhook.py)."""

import re

import pytest

from store import api_keys, users
from helpers import create_task, create_user, login, post, sql, sql_value

pytestmark = pytest.mark.db

CODE = ".globl _start\n_start:\n\tebreak\n"


def submit(client, task_id, code=CODE):
	return post(client, f"/submit/{task_id}", {"code": code}, page=f"/submit/{task_id}")


def pending(username):
	return sql_value("""SELECT count(*) FROM submissions s JOIN users u ON u.id = s.userid
		WHERE u.username = :u AND s.status IN ('queued', 'running')""", u=username)


@pytest.fixture
def student(client):
	create_user("student")
	create_task(1, "addition.toml")
	login(client, "student")
	return client


def write_task(data_dirs, name, extra=""):
	"""A minimal task file in the tasks directory."""
	(data_dirs / "tasks" / name).write_text(f'[task]\nname = "{name}"\n{extra}\n[arguments]\nrun = "--dump-cycles"\n'
		'[score]\ntestcase = "t"\n[[testcases]]\nname = "t"\n')


def test_browser_submission_is_queued(student):
	response = submit(student, 1)
	assert response.status_code == 302 and response.headers["Location"] == "/task/1"
	assert pending("student") == 1
	assert sql_value("SELECT s.status FROM results r JOIN submissions s ON s.id = r.last_submission_id") == "queued"


def test_resubmitting_supersedes_the_queued_submission(student):
	submit(student, 1, CODE)
	submit(student, 1, CODE + "# v2\n")
	assert pending("student") == 1
	assert sql_value("SELECT file FROM submissions WHERE status = 'queued'").endswith("# v2\n")
	assert sql_value("SELECT file FROM submissions WHERE status = 'superseded'") == CODE


def test_line_endings_are_normalized(student):
	submit(student, 1, CODE.replace("\n", "\r\n"))
	assert "\r" not in sql_value("SELECT file FROM submissions")


def test_empty_source_rejected(student):
	assert submit(student, 1, "   ").status_code == 400
	assert pending("student") == 0


def test_source_size_limit(app, student):
	too_big = "#" * (app.config["MAX_SOURCE_BYTES"] + 1)
	assert submit(student, 1, too_big).status_code == 413
	assert pending("student") == 0


def test_task_can_lower_the_size_limit(student, data_dirs):
	write_task(data_dirs, "tiny.toml", "max_source_bytes = 10")
	create_task(2, "tiny.toml")
	assert submit(student, 2, "#" * 11).status_code == 413


def test_request_body_cap(app, student):
	response = submit(student, 1, "#" * (app.config["MAX_CONTENT_LENGTH"] + 1))
	assert response.status_code == 413


@pytest.mark.parametrize("window, state", [
	('submit_start = "2999-01-01T00:00:00Z"', "not yet open"),
	('submit_end = "2000-01-01T00:00:00Z"', "closed"),
])
def test_submission_window(student, data_dirs, window, state):
	write_task(data_dirs, "window.toml", window)
	create_task(2, "window.toml")
	response = submit(student, 2)
	assert response.status_code == 403 and pending("student") == 0


def test_misconfigured_window_fails_closed(student, data_dirs):
	write_task(data_dirs, "broken.toml", 'submit_end = "next friday"')
	create_task(2, "broken.toml")
	assert submit(student, 2).status_code == 503


def test_missing_task_file_fails_closed(student):
	create_task(2, "does-not-exist.toml")
	assert submit(student, 2).status_code == 503


def test_unavailable_task_hidden_from_students(student):
	create_task(2, "readmem.toml", available=False)
	assert submit(student, 2).status_code == 404


def test_user_without_submit_permission(student):
	sql("UPDATE users SET can_submit = false WHERE username = 'student'")
	assert submit(student, 1).status_code == 403
	assert pending("student") == 0


def test_global_submission_switch(client, make_client, student):
	create_user("admin", admin=True)
	admin = make_client()
	login(admin, "admin")

	# the switch works even before its file exists
	post(admin, "/admin/toggle/submit/", page="/admin/")
	assert submit(student, 1).status_code == 403

	post(admin, "/admin/toggle/submit/", page="/admin/")
	assert submit(student, 1).status_code == 302


def test_pending_quota_per_user(app, student):
	limit = app.config["MAX_PENDING_PER_USER"]
	files = ["readmem.toml", "bubble.toml", "sum.toml", "cache.toml", "uart.toml"][:limit]
	for task_id, path in enumerate(files, start=2):
		create_task(task_id, path)

	for task_id in range(1, limit + 1):
		assert submit(student, task_id).status_code == 302
	assert submit(student, limit + 1).status_code == 429
	assert pending("student") == limit
	# replacing a pending submission is still possible
	assert submit(student, 1).status_code == 302


def find_key(page, stored_hash):
	"""The plaintext key on a page, recognized by its stored hash."""
	return next((t for t in re.findall(r"[A-Za-z0-9_-]{32,}", page) if users.hash_api_key(t) == stored_hash), None)


def test_admin_api_submission(client):
	student_id = create_user("student")
	admin_id = create_user("admin", admin=True)
	create_task(1, "addition.toml")
	key = api_keys.create(admin_id, "ci")

	payload = {"username": "student", "task_id": 1, "code": CODE}
	assert client.post("/api/submit", json=payload).status_code == 401
	assert client.post("/api/submit", json=payload, headers={"Authorization": "Bearer wrong"}).status_code == 401

	response = client.post("/api/submit", json=payload, headers={"Authorization": f"Bearer {key}"})
	assert response.status_code == 201
	assert str(sql_value("SELECT userid FROM submissions")) == student_id

	# the policy applies to API submissions too
	sql("UPDATE users SET can_submit = false WHERE username = 'student'")
	response = client.post("/api/submit", json=payload, headers={"Authorization": f"Bearer {key}"})
	assert response.status_code == 403

	# the key ends with its creator's administrator rights
	sql("UPDATE users SET can_submit = true WHERE username = 'student'")
	sql("UPDATE users SET admin = false WHERE id = :id", id=admin_id)
	assert client.post("/api/submit", json=payload, headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_user_api_submission(client):
	user_id = create_user("student")
	create_task(1, "addition.toml")
	login(client, "student")
	page = post(client, "/profile/api-key/generate", page="/profile/api-key").get_data(as_text=True)
	key = sql_value("SELECT user_api_key FROM users WHERE id = :id", id=user_id)
	plaintext = find_key(page, key)

	# stored hashed, shown once
	assert plaintext and key != plaintext
	assert plaintext not in client.get("/profile/api-key").get_data(as_text=True)

	api = {"Authorization": f"Bearer {plaintext}"}
	assert client.get("/api/user/tasks", headers=api).status_code == 200
	response = client.post("/api/user/submit", json={"task_id": 1, "code": CODE}, headers=api)
	assert response.status_code == 201 and pending("student") == 1

	response = client.post("/api/user/submit", json={"task_id": 1, "code": "#" * 70000}, headers=api)
	assert response.status_code == 413


def test_admin_api_key_is_stored_hashed_and_shown_once(client):
	create_user("admin", admin=True)
	login(client, "admin")
	page = post(client, "/admin/apikeys/create", {"description": "ci"}, page="/admin/apikeys").get_data(as_text=True)
	stored = sql_value("SELECT key FROM api_keys")
	plaintext = find_key(page, stored)
	assert plaintext and plaintext not in client.get("/admin/apikeys").get_data(as_text=True)


def test_malformed_api_requests_are_client_errors(client):
	create_user("student")
	admin_id = create_user("admin", admin=True)
	create_task(1, "addition.toml")
	api = {"Authorization": f"Bearer {api_keys.create(admin_id, 'ci')}"}
	for body in ([1, 2], "text", {}):
		assert client.post("/api/submit", json=body, headers=api).status_code == 400, body
	assert client.post("/api/submit", data="{not json", headers=api, content_type="application/json").status_code == 400
	for task_id in ("²", "99999999999", 99999999999, -1, 1.5, True, "1; drop"):
		response = client.post("/api/submit", json={"username": "student", "task_id": task_id, "code": CODE}, headers=api)
		assert response.status_code in (400, 404), (task_id, response.status_code)
	assert sql_value("SELECT count(*) FROM submissions") == 0
	assert client.post("/api/submit", json={"username": "student", "task_id": "1", "code": CODE}, headers=api).status_code == 201

	# ids outside the database's integer range are unknown pages, not database errors
	login(client, "admin")
	for path in ["/task/99999999999", "/submit/99999999999", "/submission/99999999999", "/task_status/99999999999",
			"/task/99999999999/history", "/submission/1/diff/99999999999", "/api/user/task/99999999999"]:
		assert client.get(path).status_code in (401, 404), path
	assert post(client, "/admin/queue/retry-errors/", {"task_id": "99999999999"}, page="/admin/queue").status_code == 302
	assert post(client, "/admin/reorder/1;99999999999/", page="/admin/tasks").status_code == 400
