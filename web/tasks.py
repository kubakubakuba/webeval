"""Task-related routes: submit, view task details, view submissions."""

import difflib
import re
import uuid

from flask import Blueprint, Response, abort, jsonify, redirect, render_template, request, session
from markdown import markdown

import submission_policy
import task_files
from auth import check_admin, check_banned, login_required
from ratelimit import SUBMIT_LIMIT, limiter
from store import submissions, tasks, users
from util import check_submission_deadlines
from webeval_common.queue import ResultCode, result_code

tasks_bp = Blueprint('tasks', __name__)


def render_rejection(e, task_name):
	"""Render the page for a submission refused by submission_policy."""
	if e.reason == 'disabled':
		return render_template('disabled.html'), 403
	if e.reason == 'user':
		return render_template('403.html'), 403
	if e.reason == 'task':
		return render_template('404.html'), 404
	if e.reason == 'too_early':
		return render_template('submit_too_early.html', task_name=task_name, start_time=e.time), 403
	if e.reason == 'too_late':
		return render_template('submit_too_late.html', task_name=task_name, end_time=e.time), 403
	return render_template('error.html', error=e.message), e.status


def editor_theme(user):
	return (user.setting('editor_theme') if user else None) or 'default'


@tasks_bp.route('/submit/<int:task_id>', methods=['GET', 'POST'])
@limiter.limit(SUBMIT_LIMIT, methods=['POST'])
@login_required
@check_banned
def submit(task_id):
	"""Submit code for a task."""
	user = users.get(session['user_id'])
	if user is None or not user.can_submit:
		return render_template('403.html'), 403

	if submission_policy.submissions_disabled():
		return render_template('disabled.html'), 403

	task = tasks.get(task_id, include_unavailable=user.admin)
	if task is None:
		return render_template('404.html'), 404

	if request.method == 'POST':
		try:
			submission_policy.submit(user.id, task_id, request.form.get('code', ''))
		except submission_policy.SubmissionRejected as e:
			return render_rejection(e, task.name)

		return redirect('/task/' + str(task_id))

	task_data = task_files.load(task.path)
	if task_data is None:
		return render_template('error.html', error='Task configuration is unavailable, please contact the course staff.'), 503

	deadlines_check = check_submission_deadlines(task_data, task.name)
	if deadlines_check:
		return deadlines_check

	# the editor starts with the last submission, or with the task's template; ?from=<id> opens an
	# earlier submission of the user (from the history)
	last = submissions.get(user.id, task_id, submissions.LAST)
	template_code = task_files.template_code(task_data)
	submission_code = (last.file if last else None) or template_code
	earlier = request.args.get('from', type=int)
	if earlier is not None:
		chosen = submissions.by_id(earlier)
		if chosen is None or chosen.userid != user.id or chosen.taskid != task_id or chosen.file is None:
			return render_template('404.html'), 404
		submission_code = chosen.file

	# the log of a rejected last submission is shown next to the editor
	error_log = None
	code = result_code(last)
	if code is not None and code > 0 and last.log:
		error_log = last.log

	task_description = markdown(task_data['task'].get('description') or '')
	# Cut the first line of the description (the title, shown separately)
	task_description = task_description.split('\n', 1)[1] if '\n' in task_description else ''

	language = "c" if task_data['task'].get('c_solution', False) else "riscv"

	return render_template('submit.html', task_name=task.name, task_id=task_id, sessions=session,
		submission_code=submission_code, template_code=template_code, language=language,
		task_description=task_description, user_theme=editor_theme(user), error_log=error_log,
		user_id=user.id, last_submission_id=last.id if last else None, from_history=earlier is not None)


@tasks_bp.route('/task/<int:task_id>')
def task(task_id):
	"""Display task details and submissions."""
	user = users.get(session.get('user_id')) if 'user_id' in session else None
	is_admin = bool(user and user.admin)

	task = tasks.get(task_id, include_unavailable=is_admin)
	task_data = task_files.load(task.path) if task else None
	if task_data is None:
		return render_template('404.html'), 404

	task_name = task_data['task']['name']
	task_arguments = task_data['arguments']['run'] + " --asm submission.S"
	if task_data['task'].get('c_solution'):
		task_arguments = task_data['arguments']['run'] + " submission"

	makefile = (task_data.get('make') or {}).get('Makefile')

	start, end = task_files.submission_window(task_data)
	deadlines = None
	if start or end:
		deadlines = {}
		if start:
			deadlines["start"] = start.astimezone()
		if end:
			deadlines["end"] = end.astimezone()

	task_info = {
		'name': task_name,
		'description': markdown(task_data['task'].get('description') or '', extensions=['codehilite']),
		'arguments': task_arguments,
		'inputs': task_data.get('inputs'),
		'id': task_id,
		'scoring': task_data['score'].get('description', ''),
		'deadlines': deadlines
	}

	# the user's last submission: its status, upload time, score and log
	last = submissions.get(user.id, task_id, submissions.LAST) if user else None
	result = result_code(last)
	score = last.score if last else None
	result_file = last.log if last else None
	time = last.time.strftime('%d.%m. %Y %H:%M:%S') if last else None

	# Get the best scores of all users the viewer may see: (userid, score, username, 1 = best)
	visible = None if is_admin else submissions.visible_to(
		user.group if user else "___none__", user.organization if user else "___none__", user.id if user else None)
	frozen_at = task_files.scoreboard_frozen_at(task_data)
	scores = [(userid, best, username, 1) for username, best, userid in submissions.best_scores(
		task_id, visible, include_hidden=is_admin, before=None if is_admin else frozen_at)]

	# the user's latest score is shown in yellow when it differs from their best one
	latest_score = None
	if last and score is not None and (user.id, score) not in {(s[0], s[1]) for s in scores}:
		scores.append((user.id, score, user.username, 0))
		latest_score = score
	scores.sort(key=lambda x: x[1])

	issue_url = None
	if result == ResultCode.INTERNAL_ERROR and result_file:
		# Parse GitlabIssue url from result file
		issue_url = re.findall(r"https://gitlab\.fel\.cvut\.cz/.+", result_file, flags=re.MULTILINE)
		issue_url = issue_url[0] if issue_url else None

	can_submit = bool(user and user.can_submit)
	if can_submit:
		try:
			can_submit = check_submission_deadlines(task_data, task_name) is None
		except ValueError:
			can_submit = False

	all_submissions = submissions.last_submissions_of_task(task_id) if is_admin else None

	return render_template('task.html', task=task_info, sessions=session, result=result, result_file=result_file,
		scores=scores, time=time, submission_found=last is not None, score=score, task_name=task_name,
		latest_score=latest_score, is_admin=is_admin, issue_url=issue_url, makefile=makefile,
		files=task_data.get('files'), displaynames=users.display_names(), can_submit=can_submit,
		user_theme=editor_theme(user), all_submissions=all_submissions,
		frozen_at=frozen_at.astimezone() if frozen_at else None, submission_id=last.id if last else None)


@tasks_bp.route('/task_status/<int:task_id>')
@login_required
def task_status(task_id):
	"""Get evaluation status for current user's submission."""
	state = submissions.status(session['user_id'], task_id)
	if state is None:
		return jsonify({'has_submission': False, 'result': None})
	return jsonify(dict(state, has_submission=True))


def _may_view(user_id):
	return str(session['user_id']) == str(user_id) or check_admin()


@tasks_bp.route('/download/<int:task_id>/<user_id:user_id>/<int:is_best>')
@login_required
def download_submission(task_id, user_id, is_best):
	"""Download submission file for a specific user (best or latest)."""
	if not _may_view(user_id):
		return render_template('403.html'), 403

	submission = submissions.get(user_id, task_id, submissions.BEST if is_best else submissions.LAST)
	code = (submission.file or "") if submission else ""

	owner = users.get(user_id)
	username = re.sub(r'[^A-Za-z0-9_.-]', '_', owner.username) if owner else "user"
	suffix = "best" if is_best else "latest"

	response = Response(code, mimetype='text/plain')
	response.headers['Content-Disposition'] = f'attachment; filename=task{task_id}_{username}_{suffix}.txt'
	return response


@tasks_bp.route('/view/<int:task_id>/<user_id:user_id>/<int:is_latest>')
@login_required
def view_latest_for_user(task_id, user_id, is_latest):
	"""View submission for a specific user (latest or best); 2 = evaluation log (administrators)."""
	if not _may_view(user_id):
		return render_template('403.html'), 403

	submission = submissions.get(user_id, task_id, submissions.LAST if is_latest else submissions.BEST)
	code = (submission.file or "") if submission else ""
	best_or_latest = "Latest" if is_latest else "Best"

	if is_latest == 2 and check_admin():
		code = (submission.log or "") if submission else ""
		best_or_latest = "Evaluation log"

	task = tasks.get(task_id)
	owner = users.get(user_id)
	username = owner.username if owner else "Unknown"
	displayname = (owner.display_name if owner else None) or username
	viewer = users.get(session['user_id'])

	return render_template('view.html', submission_code=code, task_id=task_id, user_id=user_id, is_latest=is_latest,
		sessions=session, best_or_latest=best_or_latest, task_name=task.name if task else "",
		user_theme=editor_theme(viewer), username=username, displayname=displayname)


# --- submission history ----------------------------------------------------------------------------

RESULT_NAMES = {
	ResultCode.PENDING: "Pending", ResultCode.ACCEPTED: "Accepted", ResultCode.WRONG: "Wrong answer",
	ResultCode.TIMEOUT: "Timeout", ResultCode.CACHE_CONFIG: "Cache error", ResultCode.MAKE_FAILED: "Make error",
	ResultCode.ASSEMBLY_ERROR: "Assembly error", ResultCode.INTERNAL_ERROR: "Internal evaluator error",
}


def result_name(submission):
	if submission.status == "superseded":
		return "Replaced by a newer upload"
	if submission.status == "running":
		return "Evaluating"
	if submission.status == "queued":
		return "Queued"
	if submission.result is None:
		# evaluated before results were stored per submission (or reset by an administrator then)
		return "Result not kept"
	return RESULT_NAMES.get(submission.result, "Rejected")


def _viewable_submission(submission_id):
	"""The submission, if the logged-in user may see it (their own, or any for administrators)."""
	submission = submissions.by_id(submission_id)
	if submission is None or not _may_view(submission.userid):
		abort(404)
	return submission


@tasks_bp.route('/task/<int:task_id>/history')
@login_required
def history(task_id):
	"""All submissions of the user (administrators: ?user=<id>) for a task."""
	user_id = request.args.get('user') or session['user_id']
	try:
		user_id = str(uuid.UUID(str(user_id)))
	except ValueError:
		return render_template('404.html'), 404
	if not _may_view(user_id):
		return render_template('403.html'), 403
	task = tasks.get(task_id, include_unavailable=check_admin())
	owner = users.get(user_id)
	if task is None or owner is None:
		return render_template('404.html'), 404
	last, best = submissions.last_and_best(user_id, task_id)
	rows = [dict(submission=s, has_source=has_source, result=result_name(s),
			is_last=last is not None and s.id == last.id, is_best=best is not None and s.id == best.id)
		for s, has_source in submissions.history(user_id, task_id)]
	return render_template('history.html', task=task, owner=owner, rows=rows, sessions=session,
		own=str(user_id) == str(session['user_id']))


@tasks_bp.route('/submission/<int:submission_id>')
@login_required
def view_submission(submission_id):
	submission = _viewable_submission(submission_id)
	task = tasks.get(submission.taskid, include_unavailable=True)
	owner = users.get(submission.userid)
	viewer = users.get(session['user_id'])
	task_data = task_files.load(task.path) if task else None
	language = "c" if task_data and task_data['task'].get('c_solution') else "riscv"
	return render_template('submission.html', submission=submission, result=result_name(submission),
		task=task, owner=owner, sessions=session, user_theme=editor_theme(viewer), language=language,
		own=str(submission.userid) == str(session['user_id']))


@tasks_bp.route('/submission/<int:submission_id>/status')
@login_required
def submission_status(submission_id):
	"""State of one submission (the task editor's solution test polls it)."""
	submission = _viewable_submission(submission_id)
	return jsonify(submissions.submission_state(submission, result_name(submission)))


@tasks_bp.route('/submission/<int:submission_id>/download')
@login_required
def download_by_id(submission_id):
	submission = _viewable_submission(submission_id)
	if submission.file is None:
		return render_template('404.html'), 404
	owner = users.get(submission.userid)
	response = Response(submission.file, mimetype='text/plain')
	name = re.sub(r'[^A-Za-z0-9_.-]', '_', owner.username if owner else 'user')
	response.headers['Content-Disposition'] = f'attachment; filename=task{submission.taskid}_{name}_{submission.id}.txt'
	return response


@tasks_bp.route('/submission/<int:old_id>/diff/<int:new_id>')
@login_required
def diff_submissions(old_id, new_id):
	"""Line differences between two submissions of the same task."""
	old, new = _viewable_submission(old_id), _viewable_submission(new_id)
	if old.taskid != new.taskid:
		return render_template('400.html'), 400
	if old.file is None or new.file is None:
		return render_template('error.html', error='The source of one of the submissions was removed (old submissions are not kept).'), 404
	lines = []
	for line in difflib.unified_diff(old.file.splitlines(), new.file.splitlines(),
			fromfile=f'#{old.id}', tofile=f'#{new.id}', lineterm='', n=3):
		kind = ('meta' if line.startswith(('---', '+++')) else 'hunk' if line.startswith('@@')
			else 'added' if line.startswith('+') else 'removed' if line.startswith('-') else 'context')
		lines.append((kind, line))
	task = tasks.get(old.taskid, include_unavailable=True)
	return render_template('diff.html', old=old, new=new, lines=lines, task=task, sessions=session)
