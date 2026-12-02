"""Submissions and results of the web application (SQLAlchemy, see webeval_common.queue).

The last submission of a user and task is the newest upload (possibly still pending), the best
one is the accepted submission with the lowest score; sources, scores and logs are always read
from the same submission row.
"""

from datetime import timedelta
from typing import Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import aliased, defer

from webeval_common import database, queue
from webeval_common.models import EvaluatorHeartbeat, Result, Submission, SubmissionStatistics, Task, User
from webeval_common.queue import ResultCode, result_code

LAST, BEST = "last", "best"


def submit(user_id, task_id, code) -> int:
	"""Queue an upload (submission_policy.submit checks it first); returns the submission id."""
	with database.transaction() as session:
		return queue.enqueue(session, user_id, task_id, code).id


def count_pending(user_id=None, exclude_task_id=None) -> int:
	with database.transaction() as session:
		return queue.count_pending(session, user_id, exclude_task_id)


def last_and_best(user_id, task_id) -> tuple[Optional[Submission], Optional[Submission]]:
	if user_id is None:
		return None, None
	last, best = aliased(Submission), aliased(Submission)
	with database.transaction() as session:
		row = session.execute(select(last, best).select_from(Result)
			.outerjoin(last, last.id == Result.last_submission_id)
			.outerjoin(best, best.id == Result.best_submission_id)
			.where(Result.userid == user_id, Result.taskid == task_id)).one_or_none()
	return (row[0], row[1]) if row else (None, None)


def get(user_id, task_id, which) -> Optional[Submission]:
	last, best = last_and_best(user_id, task_id)
	return best if which == BEST else last


def by_id(submission_id) -> Optional[Submission]:
	with database.transaction() as session:
		return session.get(Submission, submission_id)


def history(user_id, task_id, limit=500) -> list:
	"""The user's submissions of a task, newest first: [(Submission without file and log, has source)]."""
	with database.transaction() as session:
		rows = session.execute(select(Submission, Submission.file.is_not(None))
			.options(defer(Submission.file), defer(Submission.log))
			.where(Submission.userid == user_id, Submission.taskid == task_id)
			.order_by(Submission.id.desc()).limit(limit)).all()
	return [(submission, has_source) for submission, has_source in rows]


def status(user_id, task_id) -> Optional[dict]:
	"""State of the user's last submission of a task, for the live status on the task page."""
	with database.transaction() as session:
		last = session.scalar(select(Submission).options(defer(Submission.file), defer(Submission.log))
			.join(Result, Result.last_submission_id == Submission.id)
			.where(Result.userid == user_id, Result.taskid == task_id))
		if last is None:
			return None
		return {
			'submission_id': last.id,
			'status': last.status,
			'result': result_code(last),
			'score': last.score,
			'is_pending': last.pending,
			'is_evaluated': not last.pending,
			'queue_position': queue.queue_position(session, last),
		}


def submission_state(submission, result_name) -> dict:
	with database.transaction() as session:
		position = queue.queue_position(session, submission)
	return {
		'submission_id': submission.id,
		'status': submission.status,
		'result': result_code(submission),
		'result_name': result_name,
		'score': submission.score,
		'is_pending': submission.pending,
		'queue_position': position,
	}


def result_codes(user_id) -> dict:
	"""task id -> result code of the user's last submission (ResultCode.PENDING while pending)."""
	if user_id is None:
		return {}
	with database.transaction() as session:
		rows = session.execute(select(Result.taskid, Submission)
			.join(Submission, Submission.id == Result.last_submission_id)
			.where(Result.userid == user_id)).all()
	return {task_id: result_code(sub) for task_id, sub in rows if result_code(sub) is not None}


# --- scoreboards: (username, score, userid) ordered by score, verified users with an accepted solution

def public_only():
	return User.visibility == 0


def in_group(group):
	return (User.group == group) & User.visibility.in_((0, 2))


def in_organization(organization):
	return (User.organization == organization) & User.visibility.in_((0, 1))


def visible_to(group, organization, viewer_id):
	"""Rows the viewer may see: public, shared with their group or organization, their own."""
	return or_(User.visibility == 0,
		(User.group == group) & (User.visibility == 2),
		(User.organization == organization) & (User.visibility == 1),
		User.id == viewer_id if viewer_id is not None else False)


def best_scores(task_id, visible=None, include_hidden=False, before=None) -> list:
	"""Users hidden from the scoreboards by an administrator only with include_hidden.

	before (a frozen scoreboard): the best of the submissions uploaded before that time instead
	of the current best; users whose best result an administrator reset are left out as well."""
	if before is None:
		query = (select(User.username, Submission.score, User.id).select_from(Result)
			.join(User, User.id == Result.userid)
			.join(Submission, Submission.id == Result.best_submission_id)
			.where(Result.taskid == task_id, User.verified.is_(True), Submission.score > 0)
			.order_by(Submission.score, Submission.id))
	else:
		best = (select(Submission.userid, Submission.score, Submission.id)
			.join(Result, (Result.userid == Submission.userid) & (Result.taskid == Submission.taskid))
			.where(Submission.taskid == task_id, Submission.status == "done",
				Submission.result == int(ResultCode.ACCEPTED), Submission.score > 0,
				Submission.time < before, Result.best_submission_id.is_not(None))
			.order_by(Submission.userid, Submission.score, Submission.id)
			.ext(distinct_on(Submission.userid)).subquery())
		query = (select(User.username, best.c.score, User.id)
			.join(best, best.c.userid == User.id)
			.where(User.verified.is_(True))
			.order_by(best.c.score, best.c.id))
	if not include_hidden:
		query = query.where(User.hidden_from_scoreboard.is_(False))
	if visible is not None:
		query = query.where(visible)
	with database.transaction() as session:
		return [tuple(row) for row in session.execute(query)]


def last_submissions_of_task(task_id) -> list:
	"""(userid, result code, score, upload time, username) of every verified user (admin view)."""
	with database.transaction() as session:
		rows = session.execute(select(Result.userid, Submission, User.username).select_from(Result)
			.join(User, User.id == Result.userid)
			.join(Submission, Submission.id == Result.last_submission_id)
			.where(Result.taskid == task_id, User.verified.is_(True))
			.order_by(User.username)).all()
	return [(user_id, result_code(sub), sub.score, sub.time, username) for user_id, sub, username in rows]


# --- administration

def reevaluate(task_id, user_id, which):
	"""Evaluate the user's last or best source again; its result becomes the new best."""
	with database.transaction() as session:
		source = session.scalar(select(Submission.file)
			.join(Result, Submission.id == (Result.best_submission_id if which == BEST else Result.last_submission_id))
			.where(Result.userid == user_id, Result.taskid == task_id))
		session.execute(update(Result).where(Result.userid == user_id, Result.taskid == task_id)
			.values(best_submission_id=None))
		if source is not None:
			queue.enqueue(session, user_id, task_id, source)


def reset_user(user_id):
	"""Remove the user's best results from the scoreboards (submissions are kept)."""
	with database.transaction() as session:
		session.execute(update(Result).where(Result.userid == user_id).values(best_submission_id=None))


def reevaluate_task(task_id) -> tuple[int, int]:
	"""Evaluate every user's best (or, without an accepted one, last) source of the task again, e.g.
	after its testcases changed; the new results replace the best ones. Users with a submission in
	the queue are skipped, it is evaluated with the current task file anyway. Returns (queued, skipped)."""
	last, best = aliased(Submission), aliased(Submission)
	queued = skipped = 0
	with database.transaction() as session:
		rows = session.execute(select(Result.userid, last.status, last.file, best.file).select_from(Result)
			.outerjoin(last, last.id == Result.last_submission_id)
			.outerjoin(best, best.id == Result.best_submission_id)
			.where(Result.taskid == task_id)).all()
		for user_id, last_status, last_source, best_source in rows:
			if last_status in queue.PENDING:
				skipped += 1
				continue
			source = best_source if best_source is not None else last_source
			if source is None:
				continue
			session.execute(update(Result).where(Result.userid == user_id, Result.taskid == task_id)
				.values(best_submission_id=None))
			queue.enqueue(session, user_id, task_id, source)
			queued += 1
	return queued, skipped


def retry_internal_errors(task_id=None) -> int:
	"""Evaluate again every last submission that ended with an internal evaluator error."""
	query = (select(Result.userid, Result.taskid, Submission.file)
		.join(Submission, Submission.id == Result.last_submission_id)
		.where(Submission.status == "done", Submission.result == int(ResultCode.INTERNAL_ERROR),
			Submission.file.is_not(None)))
	if task_id is not None:
		query = query.where(Result.taskid == task_id)
	with database.transaction() as session:
		rows = session.execute(query).all()
		for user_id, row_task_id, source in rows:
			queue.enqueue(session, user_id, row_task_id, source)
	return len(rows)


# --- queue overview (admin panel, /healthz)

ALIVE_SECONDS = 300	# an evaluator not seen for longer is reported as stopped


def queue_overview() -> dict:
	"""Counts, running evaluations, evaluators and recent internal errors."""
	hour_ago = func.now() - timedelta(hours=1)
	with database.transaction() as session:
		counts = dict(session.execute(select(Submission.status, func.count())
			.where(Submission.status.in_(queue.PENDING)).group_by(Submission.status)).all())
		oldest_queued = session.scalar(select(func.min(Submission.time)).where(Submission.status == "queued"))
		finished, average = session.execute(select(func.count(),
			func.avg(func.extract("epoch", Submission.finished_at - Submission.started_at)))
			.where(Submission.status == "done", Submission.finished_at > hour_ago)).one()
		running = session.execute(select(Submission.id, Submission.taskid, Task.name, User.username,
				Submission.claimed_by, Submission.started_at, Submission.lease_expires_at, Submission.attempts)
			.join(User, User.id == Submission.userid).join(Task, Task.id == Submission.taskid)
			.where(Submission.status == "running").order_by(Submission.id)).all()
		errors = session.execute(select(Submission.id, Submission.taskid, Task.name, User.username,
				Submission.userid, Submission.finished_at)
			.join(User, User.id == Submission.userid).join(Task, Task.id == Submission.taskid)
			.where(Submission.status == "done", Submission.result == int(ResultCode.INTERNAL_ERROR),
				Submission.finished_at > func.now() - timedelta(days=7))
			.order_by(Submission.id.desc()).limit(50)).all()
		now = session.scalar(select(func.now()))
		evaluators = [dict(worker=h.worker, started_at=h.started_at, last_seen=h.last_seen, jobs_done=h.jobs_done,
				alive=(now - h.last_seen).total_seconds() < ALIVE_SECONDS or any(r.claimed_by == h.worker for r in running))
			for h in session.scalars(select(EvaluatorHeartbeat).order_by(EvaluatorHeartbeat.last_seen.desc()))]
	return {
		'queued': counts.get('queued', 0),
		'running': counts.get('running', 0),
		'oldest_queued': oldest_queued,
		'waiting_seconds': (now - oldest_queued).total_seconds() if oldest_queued else 0,
		'finished_last_hour': finished,
		'average_seconds': float(average) if average is not None else None,
		'running_jobs': running,
		'internal_errors': errors,
		'evaluators': evaluators,
		'now': now,
	}


def health() -> dict:
	"""Queue length, waiting time of the oldest queued submission, seconds since an evaluator was alive."""
	with database.transaction() as session:
		queued, oldest, now = session.execute(select(func.count(), func.min(Submission.time), func.now())
			.where(Submission.status == "queued")).one()
		last_seen = session.scalar(select(func.max(EvaluatorHeartbeat.last_seen)))
		running = session.scalar(select(func.count()).select_from(Submission).where(Submission.status == "running"))
	return {
		'queued': queued,
		'running': running,
		'oldest_queued_seconds': round((now - oldest).total_seconds()) if oldest else 0,
		'evaluator_seen_seconds': round((now - last_seen).total_seconds()) if last_seen else None,
	}


# --- grading export

def export_rows(task_ids=None, include_hidden=False, group=None, organization=None) -> list:
	"""Best results per user and task for grading: (task id, task name, username, display name,
	organization, group, best score, upload time of the best submission, number of submissions)."""
	query = (select(Task.id, Task.name, User.username, User.display_name, User.organization, User.group,
			Submission.score, Submission.time, SubmissionStatistics.submission_count)
		.select_from(Result)
		.join(Task, Task.id == Result.taskid)
		.join(User, User.id == Result.userid)
		.join(Submission, Submission.id == Result.best_submission_id)
		.outerjoin(SubmissionStatistics, (SubmissionStatistics.userid == Result.userid)
			& (SubmissionStatistics.taskid == Result.taskid))
		.where(User.verified.is_(True), Submission.score > 0)
		.order_by(Task.sequence, Task.id, Submission.score, Submission.id))
	if task_ids is not None:
		query = query.where(Task.id.in_(task_ids))
	if not include_hidden:
		query = query.where(User.hidden_from_scoreboard.is_(False))
	if group:
		query = query.where(User.group == group)
	if organization:
		query = query.where(User.organization == organization)
	with database.transaction() as session:
		return [tuple(row) for row in session.execute(query)]
