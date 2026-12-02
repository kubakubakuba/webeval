"""Upload statistics per user and task (maintained by a trigger on submissions)."""

from sqlalchemy import String, cast, or_, select

from webeval_common import database
from webeval_common.models import SubmissionStatistics, Task, User


def submission_statistics(username=None, organization=None, group=None, task=None, ascending=False) -> list:
	"""Rows with username, display_name, organization, group, task_name, task_id,
	submission_count, first_submission_time, last_submission_time."""
	query = (select(User.username, User.display_name, User.organization, User.group,
			Task.name.label("task_name"), Task.id.label("task_id"), SubmissionStatistics.submission_count,
			SubmissionStatistics.first_submission_time, SubmissionStatistics.last_submission_time)
		.join(User, User.id == SubmissionStatistics.userid)
		.join(Task, Task.id == SubmissionStatistics.taskid))
	if username:
		query = query.where(User.username.ilike(f"%{username}%"))
	if organization:
		query = query.where(User.organization.ilike(f"%{organization}%"))
	if group:
		query = query.where(User.group.ilike(f"%{group}%"))
	if task:
		query = query.where(or_(Task.name.ilike(f"%{task}%"), cast(Task.id, String).ilike(f"%{task}%")))
	count = SubmissionStatistics.submission_count
	query = query.order_by(count.asc() if ascending else count.desc(), User.username)
	with database.transaction() as s:
		return s.execute(query).all()
