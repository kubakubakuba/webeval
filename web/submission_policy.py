"""Admission policy shared by every submission path: browser, user API, admin API and Git webhook.

Everything fails closed: if the task configuration cannot be loaded, the submission is rejected.
"""

import os
import toml
import db
from util import submission_window_state

TASKS_DIR = None

SUBMIT_DISABLE_FILE = "config/.submit.disable"

# hard cap for any request body (Flask MAX_CONTENT_LENGTH); a task can only lower the source limit
MAX_REQUEST_BYTES = int(os.getenv('MAX_REQUEST_BYTES', 1024 * 1024))
# default source size limit, overridden per task by [task] max_source_bytes
MAX_SOURCE_BYTES = int(os.getenv('MAX_SOURCE_BYTES', 64 * 1024))
# queued (not yet evaluated) submissions allowed per user and in total
MAX_PENDING_PER_USER = int(os.getenv('MAX_PENDING_PER_USER', 3))
MAX_PENDING_TOTAL = int(os.getenv('MAX_PENDING_TOTAL', 500))


def init_policy(tasks_dir):
	global TASKS_DIR
	TASKS_DIR = tasks_dir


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
	if os.path.exists(SUBMIT_DISABLE_FILE):
		with open(SUBMIT_DISABLE_FILE, "r") as f:
			return f.read() == "true"
	return False


def load_task_data(task_id, is_admin=False):
	"""Load the task configuration, or None if it is missing or invalid."""
	task_path = db.get_task_path(task_id, is_admin=is_admin)
	if not task_path or not task_path[0]:
		return None

	task_file = os.path.join(TASKS_DIR, os.path.basename(task_path[0]))
	try:
		with open(task_file) as f:
			task_data = toml.load(f)
	except (OSError, toml.TomlDecodeError):
		return None

	return task_data if isinstance(task_data.get('task'), dict) else None


def source_limit(task_data):
	"""Maximum source size in bytes for a task."""
	limit = task_data['task'].get('max_source_bytes', MAX_SOURCE_BYTES)
	if not isinstance(limit, int) or limit <= 0:
		limit = MAX_SOURCE_BYTES
	return min(limit, MAX_REQUEST_BYTES)


def check_submission(user_id, task_id, code):
	"""Check whether user_id may submit code for task_id right now.

	Returns (task_name, task_data), raises SubmissionRejected otherwise."""
	if isinstance(task_id, bool) or not isinstance(task_id, (int, str)) or not str(task_id).isdigit():
		raise SubmissionRejected(400, 'task', 'Invalid task id')
	task_id = int(task_id)

	if submissions_disabled():
		raise SubmissionRejected(403, 'disabled', 'Submissions are currently disabled')

	user = db.get_user_by_id(user_id) if user_id else None
	if not user:
		raise SubmissionRejected(404, 'user', 'User not found')

	if db.is_banned(user_id):
		raise SubmissionRejected(403, 'user', 'User is banned')

	if not user[4]:  # user[4] is verified field
		raise SubmissionRejected(403, 'user', 'User is not verified')

	if not db.can_user_submit(user_id):
		raise SubmissionRejected(403, 'user', 'User account cannot submit tasks')

	is_admin = db.is_admin_by_id(user_id)
	is_admin = is_admin[0] if is_admin else False

	task = db.get_task(task_id, is_admin=is_admin)
	if not task:
		raise SubmissionRejected(404, 'task', f'Task {task_id} not found or not available')

	task_data = load_task_data(task_id, is_admin=is_admin)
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

	# a pending submission for the same task is replaced by db.submit, so it does not count
	if db.count_pending_submissions(user_id, exclude_task_id=task_id) >= MAX_PENDING_PER_USER:
		raise SubmissionRejected(429, 'quota', 'Too many submissions are waiting for evaluation, please wait for them to finish')

	if db.count_pending_submissions() >= MAX_PENDING_TOTAL:
		raise SubmissionRejected(503, 'busy', 'The evaluator is busy, please try again later')

	return (task[0], task_data)


def submit(user_id, task_id, code):
	"""Check the policy and queue the submission. Returns the task name, raises SubmissionRejected."""
	code = code.replace('\r\n', '\n') if isinstance(code, str) else code
	task_name, _ = check_submission(user_id, task_id, code)
	db.submit(user_id, int(task_id), code)
	return task_name
