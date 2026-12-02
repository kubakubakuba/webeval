"""The evaluation queue: per-submission results, atomic claims, leases, retention (COR-01..07)."""

import threading

import pytest

from store import submissions
from helpers import create_task, create_user, login, post, sql, sql_value
from webeval_common import queue
from webeval_common.queue import ResultCode

pytestmark = pytest.mark.db

A, B, C = "# source A\n", "# source B\n", "# source C\n"


@pytest.fixture
def student(db_url):
	create_task(1, "addition.toml")
	return create_user("student")


def summary(user_id, task_id=1):
	"""(last submission id, best submission id)"""
	return tuple(sql("SELECT last_submission_id, best_submission_id FROM results WHERE userid = :u AND taskid = :t",
		u=user_id, t=task_id)[0])


def row(submission_id):
	return sql("SELECT file, status, result, score, log FROM submissions WHERE id = :id", id=submission_id)[0]


def evaluate(worker, result, score=None, log=None):
	job = queue.claim_next(worker)
	assert job is not None
	assert queue.finalize(job, worker, result, score, log)
	return job


def expire_leases():
	sql("UPDATE submissions SET lease_expires_at = now() - interval '1 second' WHERE status = 'running'")


def test_rapid_submissions_keep_their_own_results(student):
	"""A is being evaluated when B arrives: A's score stays with A's source, B stays pending."""
	a = submissions.submit(student, 1, A)
	job_a = queue.claim_next("w1")
	b = submissions.submit(student, 1, B)
	assert queue.finalize(job_a, "w1", ResultCode.ACCEPTED, 40, "log A")

	assert row(a) == (A, "done", 0, 40, "log A")
	assert row(b) == (B, "queued", None, None, None)
	assert summary(student) == (b, a)	# last = the pending upload, best = the source that scored

	evaluate("w1", ResultCode.WRONG, -1, "log B")
	assert row(b) == (B, "done", 1, None, "log B")	# no score for rejected solutions
	last, best = submissions.last_and_best(student, 1)
	assert (last.id, last.file, best.id, best.file, best.score) == (b, B, a, A, 40)


def test_best_is_the_lowest_score(student):
	first = submissions.submit(student, 1, A)
	evaluate("w", ResultCode.ACCEPTED, 50)
	better = submissions.submit(student, 1, B)
	evaluate("w", ResultCode.ACCEPTED, 30)
	submissions.submit(student, 1, C)
	evaluate("w", ResultCode.ACCEPTED, 30)	# a tie keeps the earlier submission
	assert summary(student)[1] == better
	assert row(first)[3] == 50


def test_queued_submission_is_superseded_running_one_is_not(student):
	a = submissions.submit(student, 1, A)
	b = submissions.submit(student, 1, B)
	assert row(a)[1] == "superseded"
	job_b = queue.claim_next("w")
	assert job_b.id == b
	c = submissions.submit(student, 1, C)
	assert (row(b)[1], row(c)[1]) == ("running", "queued")
	assert submissions.count_pending(student) == 2
	assert submissions.count_pending(student, exclude_task_id=1) == 1	# C would be superseded
	assert queue.claim_next("w").id == c


def test_expired_lease_is_claimed_again_and_the_old_claim_is_void(student):
	s = submissions.submit(student, 1, A)
	stale = queue.claim_next("w1")
	assert queue.claim_next("w2") is None	# the lease is still valid

	expire_leases()
	fresh = queue.claim_next("w2")
	assert (fresh.id, fresh.attempt) == (s, 2)

	assert not queue.finalize(stale, "w1", ResultCode.ACCEPTED, 1, "stale")
	assert row(s)[1] == "running"
	assert queue.finalize(fresh, "w2", ResultCode.ACCEPTED, 7, "fresh")
	assert row(s) == (A, "done", 0, 7, "fresh")


def test_submission_that_keeps_killing_the_evaluator_is_given_up(student):
	s = submissions.submit(student, 1, A)
	for _ in range(queue.MAX_ATTEMPTS):
		assert queue.claim_next("w").id == s
		expire_leases()
	assert queue.claim_next("w") is None
	file, status, result, _, log = row(s)
	assert (status, result) == ("done", ResultCode.INTERNAL_ERROR) and f"submission {s}" in log


def test_failed_finalization_leaves_a_retryable_claim(student, monkeypatch):
	"""A crash inside finalize() commits nothing; the job is evaluated again after the lease."""
	s = submissions.submit(student, 1, A)
	job = queue.claim_next("w")

	def crash(*args):
		raise RuntimeError("connection lost")
	monkeypatch.setattr(queue, "_finish", crash)
	with pytest.raises(RuntimeError):
		queue.finalize(job, "w", ResultCode.ACCEPTED, 5, "log")
	monkeypatch.undo()

	assert row(s)[1:] == ("running", None, None, None)
	assert summary(student) == (s, None)
	expire_leases()
	evaluate("w", ResultCode.ACCEPTED, 5)
	assert summary(student) == (s, s)


def test_concurrent_evaluators_never_share_a_submission(student):
	ids = {submissions.submit(create_user(f"u{i}"), 1, A) for i in range(30)}
	claimed = {"w1": [], "w2": [], "w3": []}

	def work(worker):
		while (job := queue.claim_next(worker)) is not None:
			claimed[worker].append(job.id)
			assert queue.finalize(job, worker, ResultCode.WRONG, None, None)

	threads = [threading.Thread(target=work, args=(w,)) for w in claimed]
	for t in threads:
		t.start()
	for t in threads:
		t.join()

	everything = [i for jobs in claimed.values() for i in jobs]
	assert sorted(everything) == sorted(ids)	# each one exactly once
	assert sql_value("SELECT count(*) FROM submissions WHERE status <> 'done'") == 0


def test_retention_keeps_last_and_best(student):
	old_best = submissions.submit(student, 1, A)
	evaluate("w", ResultCode.ACCEPTED, 10, "log A")
	old_other = submissions.submit(student, 1, B)
	evaluate("w", ResultCode.WRONG, None, "log B")
	recent_other = submissions.submit(student, 1, B)
	evaluate("w", ResultCode.WRONG, None, "log B2")
	last = submissions.submit(student, 1, C)
	evaluate("w", ResultCode.WRONG, None, "log C")
	sql("UPDATE submissions SET time = now() - interval '400 days' WHERE id <> :r", r=recent_other)

	assert queue.purge_old_sources(365) == 1
	assert row(old_other) == (None, "done", 1, None, None)	# result kept, source and log removed
	assert row(old_best)[0] == A and row(last)[0] == C and row(recent_other)[0] == B
	assert queue.purge_old_sources(0) == 0


def test_statistics_count_every_upload(student):
	submissions.submit(student, 1, A)
	submissions.submit(student, 1, B)
	assert sql_value("SELECT submission_count FROM submission_statistics") == 2


def test_evaluator_loop_finalizes_once(student, monkeypatch):
	import evaluator
	calls = []

	def fake(job):
		calls.append(job.id)
		return ResultCode.ACCEPTED, 12, "ok"
	monkeypatch.setattr(evaluator, "evaluate_job", fake)
	s = submissions.submit(student, 1, A)
	assert evaluator.evaluate_pending() == 1
	assert calls == [s] and row(s) == (A, "done", 0, 12, "ok")


def test_evaluator_reports_missing_task_as_internal_error(student):
	import evaluator
	s = submissions.submit(student, 1, A)
	sql("UPDATE tasks SET path = 'does-not-exist.toml'")
	job = queue.claim_next("w")
	result, score, log = evaluator.evaluate_job(job)
	assert (result, score) == (ResultCode.INTERNAL_ERROR, None) and f"submission {s}" in log


# --- web ---------------------------------------------------------------------------------------

@pytest.fixture
def browser(client, student):
	login(client, "student")
	return client


def test_task_status_follows_the_latest_upload(browser, student):
	"""COR-04: an older submission finishing does not mark the latest one evaluated."""
	submissions.submit(student, 1, A)
	job = queue.claim_next("w")
	b = submissions.submit(student, 1, B)
	queue.finalize(job, "w", ResultCode.ACCEPTED, 40, "log A")

	status = browser.get("/task_status/1").get_json()
	assert status["submission_id"] == b and status["is_pending"] and status["result"] == -1

	evaluate("w", ResultCode.WRONG)
	status = browser.get("/task_status/1").get_json()
	assert status["is_evaluated"] and status["result"] == 1 and status["score"] is None


def test_downloads_pair_source_and_score(browser, student):
	submissions.submit(student, 1, A)
	evaluate("w", ResultCode.ACCEPTED, 40)
	submissions.submit(student, 1, B)
	evaluate("w", ResultCode.WRONG)
	assert browser.get(f"/download/1/{student}/1").data.decode() == A
	assert browser.get(f"/download/1/{student}/0").data.decode() == B
	page = browser.get("/task/1").data.decode()
	assert "40" in page


def test_submission_time_is_the_upload_time(browser, student):
	"""COR-05: the task page shows when the submission was uploaded, not when it was evaluated."""
	s = submissions.submit(student, 1, A)
	sql("UPDATE submissions SET time = '2030-01-02 03:04:05+00' WHERE id = :id", id=s)
	evaluate("w", ResultCode.ACCEPTED, 40)
	page = browser.get("/task/1").data.decode()
	assert "2030" in page


def test_admin_reevaluate_and_reset(client, student):
	create_user("admin", admin=True)
	login(client, "admin")
	a = submissions.submit(student, 1, A)
	evaluate("w", ResultCode.ACCEPTED, 40)
	submissions.submit(student, 1, B)
	evaluate("w", ResultCode.WRONG)

	assert post(client, f"/admin/reevaluate/1/{student}/1", page="/admin/").status_code == 302
	last, best = submissions.last_and_best(student, 1)
	assert (last.file, last.status, best) == (A, "queued", None)
	evaluate("w", ResultCode.ACCEPTED, 35)
	assert summary(student) == (last.id, last.id)

	assert post(client, f"/admin/resetresults/{student}/", page="/admin/").status_code == 302
	assert summary(student) == (last.id, None)
	assert submissions.best_scores(1) == []
	assert row(a)[0] == A	# history is kept


def test_scoreboard_visibility(student):
	sql("UPDATE users SET visibility = 2, \"group\" = 'g1' WHERE id = :u", u=student)
	submissions.submit(student, 1, A)
	evaluate("w", ResultCode.ACCEPTED, 40)
	assert submissions.best_scores(1, submissions.public_only()) == []
	assert submissions.best_scores(1, submissions.in_group("g1")) == [("student", 40, student)]
	assert submissions.best_scores(1, submissions.visible_to("g1", None, None)) == [("student", 40, student)]
	assert submissions.best_scores(1, submissions.visible_to("g2", None, student)) == [("student", 40, student)]
	assert submissions.best_scores(1, submissions.visible_to("g2", None, None)) == []


def test_new_submission_wakes_the_evaluator(student):
	import time
	import evaldb
	listener = evaldb.QueueListener()
	listener.wait(0)	# connects and listens
	try:
		threading.Timer(0.2, submissions.submit, args=(student, 1, A)).start()
		started = time.monotonic()
		listener.wait(20)
		assert time.monotonic() - started < 10
	finally:
		listener.close()


def test_long_logs_are_capped(student):
	submissions.submit(student, 1, A)
	job = queue.claim_next("w")
	log = "start\n" + "x" * (queue.MAX_LOG_CHARS * 2) + "\nsummary: PASSED\n"
	queue.finalize(job, "w", ResultCode.WRONG, None, log)
	stored = sql_value("SELECT log FROM submissions WHERE id = :id", id=job.id)
	assert len(stored) < queue.MAX_LOG_CHARS + 100
	assert stored.startswith("start") and stored.endswith("summary: PASSED\n") and "left out" in stored
	assert queue.cap_log("short") == "short" and queue.cap_log(None) is None
