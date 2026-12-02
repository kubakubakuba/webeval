"""Admin panel and pages on the store layer: rendering, audit log, re-authentication, settings."""

import io
import re
from pathlib import Path

import pytest

from helpers import DEFAULT_PASSWORD, create_task, create_user, login, post, sql, sql_value
from store import app_settings, submissions
from webeval_common import queue
from webeval_common.queue import ResultCode

pytestmark = pytest.mark.db

VALID_TASK = '''[task]
name = "Edited"
description = "# Edited\\nText"
[arguments]
run = "--dump-cycles"
[score]
description = "cycles"
testcase = "t1"
[[testcases]]
name = "t1"
'''


@pytest.fixture
def admin(client):
	admin_id = create_user("admin", admin=True)
	student_id = create_user("student")
	create_task(1, "addition.toml")
	submissions.submit(student_id, 1, "# accepted\n")
	job = queue.claim_next("w")
	queue.finalize(job, "w", ResultCode.ACCEPTED, 42, "log")
	login(client, "admin")
	client.admin_id, client.student_id = admin_id, student_id
	return client


ADMIN_PAGES = ["/admin/", "/admin/users", "/admin/tasks", "/admin/apikeys", "/admin/editor", "/admin/templates",
	"/admin/statistics", "/admin/scoreboards", "/admin/audit", "/admin/import"]
PAGES = ["/", "/scoreboard/", "/profile/", "/profile/api-key", "/task/1", "/submit/1",
	"/view/1/{student}/1", "/view/1/{student}/0", "/view/1/{student}/2", "/download/1/{student}/1"]


def test_pages_render(admin):
	for page in ADMIN_PAGES + PAGES:
		response = admin.get(page.format(student=admin.student_id))
		assert response.status_code == 200, page
	assert "student" in admin.get("/admin/users").data.decode()
	assert "42" in admin.get("/scoreboard/").data.decode()
	assert admin.get(f"/download/1/{admin.student_id}/1").data == b"# accepted\n"


def test_admin_actions_are_audited(admin):
	assert post(admin, f"/admin/ban/{admin.student_id}/", page="/admin/").status_code == 302
	action, actor, target, details = sql("SELECT action, actor, target, details FROM audit_log")[0]
	assert (action, actor, target) == ("admin.ban", "admin", f"user_id={admin.student_id}")
	assert details["status"] == 302
	assert "admin.ban" in admin.get("/admin/audit").data.decode()


def test_editor_needs_a_recent_login(admin, data_dirs):
	(data_dirs / "tasks" / "edit.toml").write_text(VALID_TASK)
	create_task(5, "edit.toml")
	with admin.session_transaction() as s:
		s["auth_time"] = 0

	response = admin.get("/admin/editor")
	assert response.status_code == 302 and response.headers["Location"].startswith("/reauth?next=/admin/editor")
	response = post(admin, "/admin/editor/save/5", {"content": VALID_TASK}, page="/admin/")
	assert response.status_code == 403 and "confirm" in response.get_json()["error"]

	assert post(admin, "/reauth", {"password": "wrong-password", "next": "/admin/editor"}, page="/reauth").status_code == 403
	response = post(admin, "/reauth", {"password": DEFAULT_PASSWORD, "next": "/admin/editor"}, page="/reauth")
	assert response.status_code == 302 and response.headers["Location"] == "/admin/editor"
	assert admin.get("/admin/editor").status_code == 200

	# no open redirect after the confirmation
	response = post(admin, "/reauth", {"password": DEFAULT_PASSWORD, "next": "//evil.example/"}, page="/reauth")
	assert response.headers["Location"] == "/"


def test_reauth_returns_to_the_page_a_form_was_sent_from(admin):
	from urllib.parse import parse_qs, urlsplit
	with admin.session_transaction() as s:
		s["auth_time"] = 0

	def next_of(referrer):
		response = post(admin, "/admin/apikeys/create", {"description": "ci"}, page="/admin/",
			headers={"Sec-Fetch-Mode": "navigate", "Referer": referrer})
		assert response.status_code == 302 and response.headers["Location"].startswith("/reauth")
		return parse_qs(urlsplit(response.headers["Location"]).query).get("next")

	# a navigating form POST cannot be repeated, the user is sent back to its page afterwards
	assert next_of("http://localhost/admin/apikeys?x=1") == ["/admin/apikeys?x=1"]
	assert next_of("https://evil.example/admin/apikeys") is None
	assert sql_value("SELECT count(*) FROM api_keys") == 0


def test_editor_refuses_invalid_task_files(admin, data_dirs):
	path = data_dirs / "tasks" / "edit.toml"
	path.write_text(VALID_TASK)
	create_task(5, "edit.toml")

	response = post(admin, "/admin/editor/save/5", {"content": "[task]\nname = 1\n"}, page="/admin/")
	assert response.status_code == 400 and "task.name must be a string" in response.get_json()["error"]
	response = post(admin, "/admin/editor/save/5", {"content": "not = [toml"}, page="/admin/")
	assert response.status_code == 400
	assert path.read_text() == VALID_TASK

	edited = VALID_TASK.replace('"Edited"', '"Edited again"') + "# " + "x" * 300 + "\n"
	assert post(admin, "/admin/editor/save/5", {"content": edited.replace("\n", "\r\n")}, page="/admin/").status_code == 200
	assert path.read_bytes() == edited.encode()	# saved with LF line ends
	# the audit log keeps the size and digest of the content, not the content
	details = sql_value("SELECT details FROM audit_log WHERE action = 'admin.save_task_file' AND details->>'status' = '200'")
	assert details["content"]["length"] == len(edited.replace("\n", "\r\n"))


def test_submission_switch_is_stored_in_the_database(admin, make_client):
	assert post(admin, "/admin/toggle/submit/", page="/admin/").status_code == 302
	assert app_settings.get(app_settings.SUBMISSIONS_DISABLED) is True
	student = make_client()
	login(student, "student")
	assert student.get("/submit/1").status_code == 403
	assert post(admin, "/admin/toggle/submit/", page="/admin/").status_code == 302
	assert student.get("/submit/1").status_code == 200


def test_hidden_users_are_not_on_the_scoreboards(admin):
	assert "student" in admin.get("/scoreboard/").data.decode()
	post(admin, f"/admin/filter/{admin.student_id}/", page="/admin/")
	assert "student" not in admin.get("/scoreboard/").data.decode()
	assert submissions.best_scores(1) == []
	post(admin, f"/admin/unfilter/{admin.student_id}/", page="/admin/")
	assert "student" in admin.get("/scoreboard/").data.decode()


def test_old_configuration_files_are_imported_once(db_url, tmp_path):
	create_user("teacher")
	(tmp_path / ".submit.disable").write_text("true")
	(tmp_path / "filter").mkdir()
	(tmp_path / "filter" / "teacher").write_text("")
	app_settings.import_legacy_config(str(tmp_path))
	assert app_settings.get(app_settings.SUBMISSIONS_DISABLED) is True
	assert sql_value("SELECT hidden_from_scoreboard FROM users WHERE username = 'teacher'") is True

	# later changes in the admin panel are not overwritten by the old files
	app_settings.put(app_settings.SUBMISSIONS_DISABLED, False)
	app_settings.import_legacy_config(str(tmp_path))
	assert app_settings.get(app_settings.SUBMISSIONS_DISABLED) is False


def test_user_import(admin):
	csv = ("new1@example.com;newuser1;New One;CZ;CTU;g1;0\n"
		"new2@example.com;newuser2;;;;;2;1;0;0;sso-login\n")

	def upload(dry_run):
		data = {"csvFile": (io.BytesIO(csv.encode()), "users.csv")}
		if dry_run:
			data["dryRun"] = "on"
		return post(admin, "/admin/import", data, page="/admin/", content_type="multipart/form-data")

	assert "Validation passed" in upload(True).data.decode()
	assert sql_value("SELECT count(*) FROM users WHERE username LIKE 'newuser%'") == 0
	upload(False)
	rows = {r[0]: r[1:] for r in sql("""SELECT username, password, password_login_enabled, sso_identifier,
		settings, "group" FROM users WHERE username LIKE 'newuser%'""")}
	assert rows["newuser1"] == ("!", True, None, None, "g1")
	assert rows["newuser2"] == ("", False, "sso-login", {"can_change_display_name": False, "can_access_api_keys": False}, None)
	# importing the same users again is refused as a whole
	assert "Username already exists" in upload(False).data.decode()
	# values the database cannot store are validation errors, not server errors
	csv = f"long@example.com;longuser;{'x' * 300};CZ;CTU;g1;0\n"
	assert "longer than 255" in upload(False).data.decode()


def test_task_rename_rejects_names_of_other_tasks(admin):
	create_task(2, "second.toml")
	sql("UPDATE tasks SET name = 'Second' WHERE id = 2")
	assert post(admin, "/admin/rename/1/Second", page="/admin/tasks").status_code == 400
	assert post(admin, "/admin/rename/1/" + "n" * 300, page="/admin/tasks").status_code == 400
	assert post(admin, "/admin/rename/1/First", page="/admin/tasks").status_code == 302
	assert sql_value("SELECT name FROM tasks WHERE id = 1") == "First"


def test_task_template_is_read_from_the_templates_directory(client, data_dirs):
	(data_dirs / "tasks" / "tpl.toml").write_text(VALID_TASK.replace('name = "Edited"', 'name = "Tpl"\ntemplate = "/etc/passwd"'))
	(data_dirs / "S_templates" / "passwd").write_text("# template code\n")
	create_task(7, "tpl.toml")
	create_user("student")
	login(client, "student")
	page = client.get("/submit/7").data.decode()
	assert "# template code" in page and "root:" not in page


def test_user_api_reports_the_submission_window(client):
	from store import users
	from datetime import datetime, timedelta, timezone
	user_id = create_user("student")
	create_task(1, "addition.toml")
	users.set_api_key(user_id, "personal-key", datetime.now(timezone.utc) + timedelta(days=1))
	response = client.get("/api/user/task/1", headers={"Authorization": "Bearer personal-key"})
	assert response.status_code == 200
	assert set(response.get_json()) >= {"start_date", "end_date", "template_code", "result_last"}


def test_sso_only_account_cannot_unlink_sso(client):
	create_user("ssouser", sso_provider="ctu_fel", sso_identifier="ssouser", password_login_enabled=False)
	sql("UPDATE users SET password_login_enabled = true WHERE username = 'ssouser'")
	login(client, "ssouser")
	sql("UPDATE users SET password_login_enabled = false WHERE username = 'ssouser'")
	assert post(client, "/sso/unlink", page="/profile/").status_code == 400
	assert sql_value("SELECT sso_identifier FROM users WHERE username = 'ssouser'") == "ssouser"


INLINE_HANDLER = re.compile(r"<[^>]+\son[a-z]+\s*=", re.I)
SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.S | re.I)


def check_page_for_csp(html, page, static_dir):
	"""No inline event handlers or inline scripts (the CSP blocks them), and every local script exists."""
	assert not INLINE_HANDLER.search(html), (page, INLINE_HANDLER.search(html).group(0))
	assert "javascript:" not in html, page
	for attributes, body in SCRIPT.findall(html):
		if 'type="application/json"' in attributes:
			continue
		assert "src=" in attributes and not body.strip(), (page, attributes, body[:80])
		src = re.search(r'src="([^"]+)"', attributes).group(1)
		if src.startswith("/static/"):
			assert (static_dir / src[len("/static/"):].split("?")[0]).is_file(), (page, src)
	for href in re.findall(r'<link[^>]+href="(/static/[^"]+)"', html):
		assert (static_dir / href[len("/static/"):].split("?")[0]).is_file(), (page, href)


def test_pages_work_with_the_content_security_policy(admin, make_client):
	static_dir = Path(__file__).resolve().parent.parent / "web" / "static"
	for page in ADMIN_PAGES + PAGES:
		response = admin.get(page.format(student=admin.student_id))
		check_page_for_csp(response.data.decode(), page, static_dir)
	policy = response.headers["Content-Security-Policy"]
	assert "script-src 'self' https://cdn.jsdelivr.net;" in policy and "unsafe" not in policy.split("script-src")[1].split(";")[0]
	assert "frame-ancestors 'none'" in policy

	anonymous = make_client()
	for page in ["/login", "/register", "/reset", "/verify", "/newpassword", "/task/1", "/scoreboard/", "/nonexistent"]:
		response = anonymous.get(page)
		check_page_for_csp(response.data.decode(), page, static_dir)

	# every handler named in data-call / data-change is defined in a static script
	scripts = "".join(p.read_text() for p in (static_dir / "js").glob("*.js"))
	for template in (static_dir.parent / "templates").glob("*.html"):
		for name in re.findall(r'data-(?:call|change)="([^"]+)"', template.read_text()):
			assert re.search(rf"function {name}\b", scripts), (template.name, name)
