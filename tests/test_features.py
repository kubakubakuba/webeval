"""Phase E features: submission history and diff, live queue status, admin queue dashboard,
re-evaluation of a task, grading export, frozen scoreboards, task file check, /healthz."""

import csv
import io
from datetime import datetime, timezone

import pytest

from helpers import create_task, create_user, login, post, sql, sql_value
from store import submissions
from webeval_common import queue
from webeval_common.queue import ResultCode

pytestmark = pytest.mark.db

TASK = '''[task]
name = "Frozen"
description = "# Frozen\\nText with $x$"
{extra}
[arguments]
run = "--dump-cycles"
[score]
testcase = "t1"
[[testcases]]
name = "t1"
'''


def evaluate(result=ResultCode.ACCEPTED, score=None):
	job = queue.claim_next("w")
	queue.finalize(job, "w", result, score, "log of %d" % job.id)
	return job.id


@pytest.fixture
def users(client, make_client):
	student = create_user("student")
	other = create_user("other")
	admin = create_user("admin", admin=True)
	create_task(1, "addition.toml")
	login(client, "student")
	admin_client = make_client()
	login(admin_client, "admin")
	return dict(client=client, admin=admin_client, student=student, other=other, admin_id=admin)


def test_history_lists_every_submission_with_view_and_diff(users):
	client, student = users["client"], users["student"]
	first = submissions.submit(student, 1, "li a0, 1\nebreak\n")
	evaluate(score=30)
	second = submissions.submit(student, 1, "li a0, 2\nebreak\n")
	evaluate(ResultCode.WRONG)

	page = client.get("/task/1/history").get_data(as_text=True)
	assert f"/submission/{first}" in page and f"/submission/{second}" in page
	assert "Wrong answer" in page and "Accepted" in page and ">best<" in page and ">last<" in page
	assert f"/submit/1?from={first}" in page

	view = client.get(f"/submission/{first}").get_data(as_text=True)
	assert "li a0, 1" in view and f"log of {first}" in view
	assert client.get(f"/submission/{first}/download").data == b"li a0, 1\nebreak\n"

	diff = client.get(f"/submission/{first}/diff/{second}").get_data(as_text=True)
	assert '<div class="removed">-li a0, 1</div>' in diff and '<div class="added">+li a0, 2</div>' in diff

	# an earlier version opens in the editor
	assert "li a0, 1" in client.get(f"/submit/1?from={first}").get_data(as_text=True)


def test_history_of_other_users_is_private(users, make_client):
	theirs = submissions.submit(users["other"], 1, "secret code\n")
	client = users["client"]
	assert client.get(f"/task/1/history?user={users['other']}").status_code == 403
	assert client.get(f"/submission/{theirs}").status_code == 404
	assert client.get(f"/submission/{theirs}/download").status_code == 404
	mine = submissions.submit(users["student"], 1, "mine\n")
	assert client.get(f"/submission/{mine}/diff/{theirs}").status_code == 404
	assert client.get(f"/submit/1?from={theirs}").status_code == 404
	assert client.get("/task/1/history?user=not-a-uuid").status_code == 404

	admin = users["admin"]
	assert "secret code" in admin.get(f"/submission/{theirs}").get_data(as_text=True)
	assert f"/submission/{theirs}" in admin.get(f"/task/1/history?user={users['other']}").get_data(as_text=True)


def test_removed_sources_are_reported(users):
	old = submissions.submit(users["student"], 1, "old\n")
	evaluate(ResultCode.WRONG)
	new = submissions.submit(users["student"], 1, "new\n")
	sql("UPDATE submissions SET file = NULL WHERE id = :id", id=old)
	client = users["client"]
	assert "source removed" in client.get("/task/1/history").get_data(as_text=True)
	assert client.get(f"/submission/{old}/download").status_code == 404
	assert client.get(f"/submission/{old}/diff/{new}").status_code == 404


def test_task_status_reports_the_queue_position(users):
	submissions.submit(users["other"], 1, "first\n")
	submissions.submit(users["student"], 1, "second\n")
	status = users["client"].get("/task_status/1").get_json()
	assert status["status"] == "queued" and status["queue_position"] == 1 and status["is_pending"]
	queue.claim_next("w")
	assert users["client"].get("/task_status/1").get_json()["queue_position"] == 0
	queue.claim_next("w")
	status = users["client"].get("/task_status/1").get_json()
	assert status["status"] == "running" and status["queue_position"] is None


def test_queue_dashboard_and_health(users, client):
	health = client.get("/healthz")
	assert health.status_code == 503 and health.get_json()["evaluator"] is False

	queue.heartbeat("host:1")
	submissions.submit(users["student"], 1, "x\n")
	health = client.get("/healthz")
	assert health.status_code == 200
	assert health.get_json().items() >= {"status": "ok", "database": True, "queued": 1}.items()

	queue.claim_next("host:1")
	queue.heartbeat("host:1", jobs_done=1)
	overview = submissions.queue_overview()
	assert overview["running"] == 1 and overview["evaluators"][0]["jobs_done"] == 1
	page = users["admin"].get("/admin/queue").get_data(as_text=True)
	assert "host:1" in page and "running" in page


def test_reevaluate_task_and_retry_internal_errors(users):
	student, other = users["student"], users["other"]
	submissions.submit(student, 1, "best\n")
	evaluate(score=10)
	submissions.submit(other, 1, "broken\n")
	evaluate(ResultCode.INTERNAL_ERROR)

	assert post(users["admin"], "/admin/queue/retry-errors/", page="/admin/queue").status_code == 302
	assert sql_value("SELECT file FROM submissions WHERE status = 'queued'") == "broken\n"

	# the other user's retry is still queued: skipped; the student's best is evaluated again
	response = post(users["admin"], "/admin/queue/reevaluate-task/", {"task_id": 1}, page="/admin/queue")
	assert response.status_code == 302 and "1+submissions+queued" in response.headers["Location"]
	assert sql_value("SELECT best_submission_id FROM results WHERE userid = :u", u=student) is None
	assert sql_value("SELECT count(*) FROM submissions WHERE status = 'queued' AND file = 'best\n'") == 1
	assert sql_value("SELECT action FROM audit_log ORDER BY id DESC LIMIT 1") == "admin.reevaluate_task"


def test_grading_export(users):
	student, other = users["student"], users["other"]
	sql("""UPDATE users SET display_name = '=HYPERLINK("http://x")', "group" = 'g1' WHERE id = :u""", u=student)
	submissions.submit(student, 1, "a\n")
	evaluate(score=10)
	submissions.submit(other, 1, "b\n")
	evaluate(score=20)
	hidden = create_user("teacher")
	sql("UPDATE users SET hidden_from_scoreboard = true WHERE id = :u", u=hidden)
	submissions.submit(hidden, 1, "c\n")
	evaluate(score=5)

	rows = list(csv.DictReader(io.StringIO(users["admin"].get("/admin/export.csv").get_data(as_text=True))))
	assert [(r["username"], r["best_score"], r["points"]) for r in rows] == [("student", "10", "6"), ("other", "20", "5")]
	assert rows[0]["display_name"].startswith("'=")	# no formulas in spreadsheets
	assert rows[0]["submissions"] == "1"

	rows = list(csv.DictReader(io.StringIO(users["admin"].get("/admin/export.csv?group=g1&hidden=1").get_data(as_text=True))))
	assert [r["username"] for r in rows] == ["student"]
	assert users["client"].get("/admin/export.csv").status_code in (302, 403)


def test_frozen_scoreboard(users, data_dirs):
	(data_dirs / "tasks" / "frozen.toml").write_text(TASK.format(extra='scoreboard_freeze = "2026-01-01T00:00:00Z"'))
	create_task(2, "frozen.toml", name="Frozen")
	student = users["student"]
	early = submissions.submit(student, 2, "early\n")
	evaluate(score=50)
	submissions.submit(student, 2, "late\n")
	evaluate(score=20)
	sql("UPDATE submissions SET time = '2025-12-31T12:00:00Z' WHERE id = :id", id=early)

	assert submissions.best_scores(2) == [("student", 20, student)]
	assert submissions.best_scores(2, before=datetime(2026, 1, 1, tzinfo=timezone.utc)) == [("student", 50, student)]

	anonymous_board = users["client"].get("/scoreboard/").get_data(as_text=True)
	assert "Frozen: results uploaded before" in anonymous_board
	task_page = users["client"].get("/task/2").get_data(as_text=True)
	assert "Frozen: results uploaded before" in task_page and ">50<" in task_page
	# administrators see the live results
	assert ">20<" in users["admin"].get("/task/2").get_data(as_text=True)

	(data_dirs / "tasks" / "frozen.toml").write_text(TASK.format(
		extra='scoreboard_freeze = "2026-01-01T00:00:00Z"\nscoreboard_unfreeze = "2026-01-02T00:00:00Z"'))
	assert "Frozen: results" not in users["client"].get("/scoreboard/").get_data(as_text=True)


def test_task_editor_check(users):
	admin = users["admin"]
	result = post(admin, "/admin/editor/check", {"content": "[task]\nname = 3\n"}, page="/admin/").get_json()
	assert result["valid"] is False and "task.name must be a string" in result["errors"]
	result = post(admin, "/admin/editor/check", {"content": TASK.format(extra='template = "missing.S"')}, page="/admin/").get_json()
	assert result["valid"] and result["name"] == "Frozen" and "<p>Text with $x$</p>" in result["description_html"]
	assert result["testcases"] == [{"name": "t1", "private": False}] and result["template_exists"] is False
	# browsers send form text with CRLF line ends
	crlf = TASK.format(extra="template = 'x.S'").replace("\n", "\r\n")
	assert post(admin, "/admin/editor/check", {"content": crlf}, page="/admin/").get_json()["valid"]
	result = post(admin, "/admin/editor/check", {"content": TASK.format(extra='scoreboard_freeze = "soon"')}, page="/admin/").get_json()
	assert "task.scoreboard_freeze must look like 2026-01-31T23:59:59Z (UTC)" in result["errors"]


def test_new_pages_work_with_the_content_security_policy(users):
	from pathlib import Path
	from test_admin import check_page_for_csp
	static_dir = Path(__file__).resolve().parent.parent / "web" / "static"
	first = submissions.submit(users["student"], 1, "a\n")
	evaluate(ResultCode.ASSEMBLY_ERROR)
	second = submissions.submit(users["student"], 1, "b\n")
	for page in ["/task/1/history", f"/submission/{first}", f"/submission/{first}/diff/{second}", "/submit/1",
			f"/submit/1?from={first}"]:
		response = users["client"].get(page)
		assert response.status_code == 200, page
		check_page_for_csp(response.get_data(as_text=True), page, static_dir)
	response = users["admin"].get("/admin/queue")
	check_page_for_csp(response.get_data(as_text=True), "/admin/queue", static_dir)


def test_task_editor_tests_a_solution(users, data_dirs):
	from store import app_settings
	(data_dirs / "tasks" / "notyet.toml").write_text(TASK.format(extra='submit_start = "2099-01-01T00:00:00Z"\ntemplate = "addition.S"'))
	create_task(3, "notyet.toml", name="Not yet")
	app_settings.put(app_settings.SUBMISSIONS_DISABLED, True)
	admin = users["admin"]

	assert "code" in admin.get("/admin/editor/template/3").get_json()
	assert post(admin, "/admin/editor/test/3", {"code": "  "}, page="/admin/").status_code == 400
	# neither the window nor the global switch stop a test
	response = post(admin, "/admin/editor/test/3", {"code": "li a0, 1\r\nebreak\r\n"}, page="/admin/")
	submission_id = response.get_json()["submission_id"]
	assert sql_value("SELECT file FROM submissions WHERE id = :id", id=submission_id) == "li a0, 1\nebreak\n"

	state = admin.get(f"/submission/{submission_id}/status").get_json()
	assert state["status"] == "queued" and state["queue_position"] == 0 and state["result_name"] == "Queued"
	evaluate(score=7)
	state = admin.get(f"/submission/{submission_id}/status").get_json()
	assert state["result_name"] == "Accepted" and state["score"] == 7 and not state["is_pending"]
	# students cannot read others' submissions or use the editor
	assert users["client"].get(f"/submission/{submission_id}/status").status_code == 404
	assert post(users["client"], "/admin/editor/test/3", {"code": "x"}, page="/").status_code in (302, 403)


def test_task_validation_requires_the_data_of_enabled_checks():
	import task_files
	text = TASK.format(extra="").replace('name = "t1"', 'name = "t1"\ndo_compare_memory = true')
	assert task_files.check_text(text) == ["testcases[0].do_compare_memory is set but [[testcases.reference_mem]] is missing"]
	assert task_files.check_text(text + "[[testcases.reference_mem]]\n0x400 = 1\n") == []
	# every task file of the repository is valid
	import glob, os
	root = os.path.join(os.path.dirname(__file__), "..", "tasks")
	for path in glob.glob(os.path.join(root, "*.toml")):
		assert task_files.check_text(open(path, encoding="utf-8").read()) == [], path


def test_malformed_ids_are_not_found_and_legacy_results_are_labelled(users):
	admin = users["admin"]
	for path in ["/view/1/not-a-uuid/1", "/download/1/123/1"]:
		assert admin.get(path).status_code == 404, path
	assert post(admin, "/admin/ban/not-a-uuid/", page="/admin/").status_code == 404
	from store import users as user_store
	assert user_store.get("garbage") is None and user_store.is_admin("garbage") is False
	assert user_store.session_state("garbage") is None
	# a session with a broken user id is dropped, not a server error
	with users["client"].session_transaction() as s:
		s["user_id"] = "garbage"
	assert users["client"].get("/profile/").status_code == 302

	# submissions evaluated before results were stored per submission have no result
	old = submissions.submit(users["student"], 1, "old\n")
	sql("UPDATE submissions SET status = 'done' WHERE id = :id", id=old)
	login(users["client"], "student")
	assert "Result not kept" in users["client"].get("/task/1/history").get_data(as_text=True)

	# git-linked usernames contain ':', the download name is safe
	sql("UPDATE users SET username = 'student:gitname' WHERE id = :u", u=users["student"])
	disposition = admin.get(f"/download/1/{users['student']}/0").headers["Content-Disposition"]
	assert disposition.endswith("task1_student_gitname_latest.txt")
