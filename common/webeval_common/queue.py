"""The evaluation queue: uploads, claims and results of submissions (web and evaluator).

Every upload is a submissions row that keeps its own source, status, result, score and log;
results only points to the last and the best submission of a user and task, so a score can never
be shown with a different source than the one that earned it.

	web:        enqueue()                      queued (an older queued upload becomes superseded)
	evaluator:  claim_next() -> evaluate -> finalize()      running -> done

A claim is a lease: when an evaluator dies, the submission is claimed again once the lease
expires, up to MAX_ATTEMPTS times; finalize() of a lost claim changes nothing. The submission and
the results summary are updated in one transaction.
"""

import enum
import os
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from webeval_common import database
from webeval_common.models import EvaluatorHeartbeat, Result, Submission, Task

NOTIFY_CHANNEL = "webeval_queue"
LEASE_SECONDS = int(os.getenv("EVAL_LEASE_SECONDS", "900"))
MAX_ATTEMPTS = 3
# the stored evaluation log of one submission (each tool's output is capped by the sandbox as well,
# but a task with many testcases collects many of them)
MAX_LOG_CHARS = int(os.getenv("EVAL_MAX_LOG_CHARS", str(256 * 1024)))
PENDING = ("queued", "running")


class ResultCode(enum.IntEnum):
	PENDING = -1	# not stored, readers report it for queued and running submissions
	ACCEPTED = 0
	WRONG = 1
	TIMEOUT = 2		# a testcase hit the cycle limit or the time limit
	CACHE_CONFIG = 3	# missing or invalid "#pragma cache:" line
	MAKE_FAILED = 4
	ASSEMBLY_ERROR = 5
	INTERNAL_ERROR = 99


@dataclass(frozen=True)
class Job:
	"""A claimed submission."""
	id: int
	user_id: str
	task_id: int
	source: str
	task_path: Optional[str]
	attempt: int


def result_code(submission: Optional[Submission]) -> Optional[int]:
	"""The submission's result as shown to users: PENDING while it waits or is being evaluated."""
	if submission is None:
		return None
	return int(ResultCode.PENDING) if submission.pending else submission.result


# --- web ---------------------------------------------------------------------------------------

def enqueue(session: Session, user_id, task_id, source) -> Submission:
	"""Queue a new upload. A still queued upload of the same task is superseded (it is never
	evaluated); one that is already being evaluated finishes normally."""
	# the results row is locked first, so uploads of one user and task are serialized
	session.execute(insert(Result).values(userid=user_id, taskid=task_id).on_conflict_do_update(
		index_elements=[Result.userid, Result.taskid], set_={"last_submission_id": Result.last_submission_id}))
	session.execute(update(Submission)
		.where(Submission.userid == user_id, Submission.taskid == task_id, Submission.status == "queued")
		.values(status="superseded", finished_at=func.now()))
	submission = Submission(userid=user_id, taskid=task_id, file=source)
	session.add(submission)
	session.flush()
	session.execute(update(Result).where(Result.userid == user_id, Result.taskid == task_id)
		.values(last_submission_id=submission.id))
	notify(session)
	return submission


def notify(session: Session):
	"""Wake up the evaluators (delivered when the transaction commits)."""
	session.execute(text("SELECT pg_notify(:channel, '')"), {"channel": NOTIFY_CHANNEL})


def count_pending(session: Session, user_id=None, exclude_task_id=None) -> int:
	"""Submissions waiting for or in evaluation, in total or of one user. A queued upload of
	exclude_task_id is not counted: the next upload of that task supersedes it."""
	query = select(func.count()).select_from(Submission).where(Submission.status.in_(PENDING))
	if user_id is not None:
		query = query.where(Submission.userid == user_id)
	if exclude_task_id is not None:
		query = query.where(or_(Submission.taskid != exclude_task_id, Submission.status != "queued"))
	return session.scalar(query)


def queue_position(session: Session, submission: Submission) -> Optional[int]:
	"""How many submissions an evaluator takes before this queued one (0 = it is next), None when
	it is not queued. Evaluators take the oldest queued submission first."""
	if submission.status != "queued":
		return None
	return session.scalar(select(func.count()).select_from(Submission)
		.where(Submission.status == "queued", Submission.id < submission.id))


# --- evaluator ---------------------------------------------------------------------------------

HEARTBEAT_KEEP = timedelta(days=7)


def heartbeat(worker: str, jobs_done: int = 0):
	"""Record that the evaluator process is alive (shown in the admin panel and /healthz).
	Entries of processes not seen for a week are removed."""
	with database.transaction() as session:
		session.execute(insert(EvaluatorHeartbeat).values(worker=worker, jobs_done=jobs_done)
			.on_conflict_do_update(index_elements=[EvaluatorHeartbeat.worker], set_={
				"last_seen": func.now(),
				"jobs_done": EvaluatorHeartbeat.jobs_done + jobs_done}))
		session.execute(EvaluatorHeartbeat.__table__.delete()
			.where(EvaluatorHeartbeat.last_seen < func.now() - HEARTBEAT_KEEP))


def claim_next(worker: str, lease_seconds: int = None, max_attempts: int = MAX_ATTEMPTS) -> Optional[Job]:
	"""Claim the oldest queued submission (or one whose evaluator's lease expired)."""
	lease = timedelta(seconds=LEASE_SECONDS if lease_seconds is None else lease_seconds)
	while True:
		with database.transaction() as session:
			candidate = (select(Submission.id)
				.where(or_(Submission.status == "queued",
					and_(Submission.status == "running", Submission.lease_expires_at < func.now())))
				.order_by(Submission.id).limit(1)
				.with_for_update(skip_locked=True)
				.scalar_subquery())
			row = session.execute(update(Submission).where(Submission.id == candidate)
				.values(status="running", attempts=Submission.attempts + 1, claimed_by=worker,
					started_at=func.now(), lease_expires_at=func.now() + lease)
				.returning(Submission.id, Submission.userid, Submission.taskid, Submission.file, Submission.attempts)
			).one_or_none()
			if row is None:
				return None

			if row.attempts > max_attempts:
				# the evaluator died on every attempt (crash, out of memory, killed): give up
				_finish(session, row.id, row.userid, row.taskid, ResultCode.INTERNAL_ERROR, None,
					f"The evaluation of submission {row.id} was aborted repeatedly.\n"
					"Please report it to the course staff together with the submission number.\n")
				continue

			task_path = session.scalar(select(Task.path).where(Task.id == row.taskid))
			return Job(id=row.id, user_id=row.userid, task_id=row.taskid, source=row.file or "",
				task_path=task_path, attempt=row.attempts)


def finalize(job: Job, worker: str, result: ResultCode, score: Optional[int], log: Optional[str]) -> bool:
	"""Store the result of a claimed submission and update the summary, in one transaction.
	Returns False (and changes nothing) when the claim was lost, e.g. after its lease expired."""
	with database.transaction() as session:
		_lock_summary(session, job.user_id, job.task_id)
		owned = session.scalar(select(Submission.id).where(Submission.id == job.id,
			Submission.status == "running", Submission.claimed_by == worker,
			Submission.attempts == job.attempt).with_for_update())
		if owned is None:
			session.rollback()
			return False
		_finish(session, job.id, job.user_id, job.task_id, result, score, log)
		return True


def _lock_summary(session: Session, user_id, task_id):
	session.execute(insert(Result).values(userid=user_id, taskid=task_id).on_conflict_do_update(
		index_elements=[Result.userid, Result.taskid], set_={"last_submission_id": Result.last_submission_id}))


def cap_log(log: Optional[str], limit: int = None) -> Optional[str]:
	"""Keep the head and the tail of a log longer than the limit (the summary is printed last)."""
	limit = MAX_LOG_CHARS if limit is None else limit
	if log is None or len(log) <= limit:
		return log
	half = limit // 2
	return log[:half] + f"\n[... {len(log) - 2 * half} characters of the log left out ...]\n" + log[-half:]


def _finish(session: Session, submission_id, user_id, task_id, result, score, log):
	result = ResultCode(result)
	log = cap_log(log)
	if result != ResultCode.ACCEPTED:
		score = None
	session.execute(update(Submission).where(Submission.id == submission_id).values(
		status="done", result=int(result), score=score, log=log,
		finished_at=func.now(), lease_expires_at=None))

	# best = the lowest positive score of an accepted submission (the earlier one on a tie)
	if result == ResultCode.ACCEPTED and score is not None and score > 0:
		_lock_summary(session, user_id, task_id)
		best_score = session.scalar(select(Submission.score)
			.join(Result, Result.best_submission_id == Submission.id)
			.where(Result.userid == user_id, Result.taskid == task_id))
		if best_score is None or score < best_score:
			session.execute(update(Result).where(Result.userid == user_id, Result.taskid == task_id)
				.values(best_submission_id=submission_id))


# --- retention ---------------------------------------------------------------------------------

def purge_old_sources(days: int) -> int:
	"""Remove the source and log of finished submissions older than `days` that are neither the
	last nor the best submission of their user and task; result, score and times are kept."""
	if days <= 0:
		return 0
	referenced = select(Result.userid).where(or_(Result.last_submission_id == Submission.id,
		Result.best_submission_id == Submission.id))
	with database.transaction() as session:
		purged = session.execute(update(Submission)
			.where(Submission.status.in_(("done", "superseded")),
				Submission.time < func.now() - timedelta(days=days),
				or_(Submission.file.is_not(None), Submission.log.is_not(None)),
				~referenced.exists())
			.values(file=None, log=None))
		return purged.rowcount
