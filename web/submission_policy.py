"""Admission policy shared by every submission path: browser, user API, admin API and Git webhook.

Everything fails closed: if the task configuration cannot be loaded, the submission is rejected.
"""

import settings
import task_files
from store import app_settings, submissions, tasks, users
from util import submission_window_state

# request size cap (MAX_CONTENT_LENGTH), default source limit (MAX_SOURCE_BYTES) and the pending
# quotas (MAX_PENDING_PER_USER / MAX_PENDING_TOTAL) are app settings, see settings.py

class SubmissionRejected(Exception):
	"""A submission was refused; reason is a short code, status the HTTP status to answer with."""

	def __init__(self, status, reason, message, time=None):
		super().__init__(message)
		self.status = status
		self.reason = reason
		self.message = message
		self.time = time


def submissions_disabled():
	"""The administrator's global submission switch (admin panel)."""
	return app_settings.get(app_settings.SUBMISSIONS_DISABLED, False) is True


def set_submissions_disabled(disabled, user_id=None):
	"""Set the global submission switch."""
	app_settings.put(app_settings.SUBMISSIONS_DISABLED, bool(disabled), user_id)


def load_task_data(task_id, is_admin=False):
	"""The task's configuration, or None if the task or its file is missing or invalid."""
	task = tasks.get(task_id, include_unavailable=is_admin)
	return task_files.load(task.path) if task else None


def source_limit(task_data):
	"""Maximum source size in bytes for a task."""
	limit = task_data['task'].get('max_source_bytes', settings.get('MAX_SOURCE_BYTES'))
	if not isinstance(limit, int) or limit <= 0:
		limit = settings.get('MAX_SOURCE_BYTES')
	return min(limit, settings.get('MAX_CONTENT_LENGTH'))


def check_submission(user_id, task_id, code):
	"""Check whether user_id may submit code for task_id right now.

	Returns (task_name, task_data), raises SubmissionRejected otherwise."""
	task_id = tasks.valid_id(task_id)
	if task_id is None:
		raise SubmissionRejected(400, 'task', 'Invalid task id')

	if submissions_disabled():
		raise SubmissionRejected(403, 'disabled', 'Submissions are currently disabled')

	user = users.get(user_id)
	if not user:
		raise SubmissionRejected(404, 'user', 'User not found')

	if user.banned:
		raise SubmissionRejected(403, 'user', 'User is banned')

	if not user.verified:
		raise SubmissionRejected(403, 'user', 'User is not verified')

	if not user.can_submit:
		raise SubmissionRejected(403, 'user', 'User account cannot submit tasks')

	task = tasks.get(task_id, include_unavailable=user.admin)
	if not task:
		raise SubmissionRejected(404, 'task', f'Task {task_id} not found or not available')

	task_data = task_files.load(task.path)
	if task_data is None:
		raise SubmissionRejected(503, 'config', 'Task configuration is unavailable, please contact the course staff')

	try:
		state, time = submission_window_state(task_data)
	except (ValueError, TypeError):
		raise SubmissionRejected(503, 'config', 'Task submission window is misconfigured, please contact the course staff')

	if state == 'too_early':
		raise SubmissionRejected(403, 'too_early', f'Task submissions not yet open. Opens at {time} UTC', time=time)

	if state == 'too_late':
		raise SubmissionRejected(403, 'too_late', f'Task submissions closed. Deadline was {time} UTC', time=time)

	if not isinstance(code, str) or not code.strip():
		raise SubmissionRejected(400, 'source', 'The submitted source is empty')

	limit = source_limit(task_data)
	if len(code.encode('utf-8')) > limit:
		raise SubmissionRejected(413, 'source', f'The submitted source is too large (maximum is {limit} bytes)')

	# a queued submission of the same task is superseded by this one, so it does not count
	if submissions.count_pending(user_id, exclude_task_id=task_id) >= settings.get('MAX_PENDING_PER_USER'):
		raise SubmissionRejected(429, 'quota', 'Too many submissions are waiting for evaluation, please wait for them to finish')

	if submissions.count_pending() >= settings.get('MAX_PENDING_TOTAL'):
		raise SubmissionRejected(503, 'busy', 'The evaluator is busy, please try again later')

	return (task.name, task_data)


def submit(user_id, task_id, code):
	"""Check the policy and queue the submission. Returns the task name, raises SubmissionRejected."""
	code = code.replace('\r\n', '\n') if isinstance(code, str) else code
	task_name, _ = check_submission(user_id, task_id, code)
	submissions.submit(user_id, tasks.valid_id(task_id), code)
	return task_name
