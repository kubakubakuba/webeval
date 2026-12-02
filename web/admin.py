"""Admin panel routes and functionality.

Every state-changing request of this blueprint is recorded in the audit log (auth.admin_required);
editing task files, templates and API keys additionally needs a recent login (auth.recent_login_required).
"""

import csv
import glob
import io
import os
import re
import tempfile
from datetime import timezone
from urllib.parse import urlencode

import toml
from flask import Blueprint, Response, jsonify, redirect, render_template, request, session
from markdown import markdown

import settings
import submission_policy
import task_files
import util
from auth import admin_required, recent_login_required
from store import api_keys, audit, statistics, submissions, tasks, user_import, users

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def _write_atomically(path, content):
	"""Replace a file without leaving it half-written (the evaluator may read it at any time)."""
	fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.edit-')
	try:
		with os.fdopen(fd, 'w', encoding='utf-8') as f:
			f.write(content)
		os.chmod(tmp, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644)
		os.replace(tmp, path)
	except BaseException:
		if os.path.exists(tmp):
			os.unlink(tmp)
		raise


def _clean_description(description):
	description = (description or '').strip()
	return re.sub(r'[<>"\'&]', '', description)[:255] or None


# --- dashboard ---------------------------------------------------------------------------------

@admin_bp.route('/')
@admin_required
def admin():
	"""Main admin panel - dashboard with navigation."""
	return render_template('admin.html', sessions=session, submit_disabled=submission_policy.submissions_disabled())


@admin_bp.route('/toggle/submit/', methods=['POST'])
@admin_required
def toggle_submit():
	"""Toggle submission availability globally."""
	submission_policy.set_submissions_disabled(not submission_policy.submissions_disabled(), session['user_id'])
	return redirect('/admin')


@admin_bp.route('/audit')
@admin_required
def audit_log():
	"""The latest administrative actions."""
	entries = audit.recent(limit=500, action=request.args.get('action') or None, actor=request.args.get('actor') or None)
	return render_template('admin_audit.html', sessions=session, entries=entries)


# --- users -------------------------------------------------------------------------------------

@admin_bp.route('/users')
@admin_required
def admin_users():
	"""User management page."""
	all_users = users.all_users()
	others = [user for user in all_users if user.id != session['user_id']]
	return render_template('admin_users.html', sessions=session, users=others, all_users=all_users)


@admin_bp.route('/ban/<user_id:user_id>/', methods=['POST'])
@admin_required
def ban(user_id):
	users.ban(user_id)
	return redirect('/admin/users')


@admin_bp.route('/unban/<user_id:user_id>/', methods=['POST'])
@admin_required
def unban(user_id):
	users.unban(user_id)
	return redirect('/admin/users')


@admin_bp.route('/filter/<user_id:user_id>/', methods=['POST'])
@admin_required
def filter_user(user_id):
	"""Hide a user from the scoreboards."""
	users.set_fields(user_id, hidden_from_scoreboard=True)
	return redirect('/admin/users')


@admin_bp.route('/unfilter/<user_id:user_id>/', methods=['POST'])
@admin_required
def unfilter_user(user_id):
	"""Show a hidden user on the scoreboards again."""
	users.set_fields(user_id, hidden_from_scoreboard=False)
	return redirect('/admin/users')


@admin_bp.route('/resetorg/<user_id:user_id>/', methods=['POST'])
@admin_required
def reset_org(user_id):
	users.set_fields(user_id, organization=None, country=None)
	return redirect('/admin/users')


@admin_bp.route('/setgroup/<user_id:user_id>/<string:group>/', methods=['POST'])
@admin_required
def set_group(user_id, group):
	users.set_fields(user_id, group=group)
	return redirect('/admin/users')


@admin_bp.route('/setorg/<user_id:user_id>/<string:country>/<string:org>/', methods=['POST'])
@admin_required
def set_org(user_id, country, org):
	users.set_fields(user_id, country=country, organization=org)
	return redirect('/admin/users')


@admin_bp.route('/togglesubmit/<user_id:user_id>/<int:can_submit>/', methods=['POST'])
@admin_required
def toggle_can_submit(user_id, can_submit):
	users.set_fields(user_id, can_submit=can_submit == 1)
	return redirect('/admin/users')


@admin_bp.route('/toggledisplayname/<user_id:user_id>/<int:can_change>/', methods=['POST'])
@admin_required
def toggle_display_name(user_id, can_change):
	users.set_setting(user_id, 'can_change_display_name', can_change == 1)
	return redirect('/admin/users')


@admin_bp.route('/toggleapikey/<user_id:user_id>/<int:can_access>/', methods=['POST'])
@admin_required
def toggle_api_key(user_id, can_access):
	users.set_setting(user_id, 'can_access_api_keys', can_access == 1)
	return redirect('/admin/users')


@admin_bp.route('/resetresults/<user_id:userid>/', methods=['POST'])
@admin_required
def reset_results(userid):
	"""Remove the user's best results from the scoreboards."""
	submissions.reset_user(userid)
	return redirect('/admin/users')


@admin_bp.route('/reevaluate/<int:task_id>/<user_id:user_id>/<int:is_best>', methods=['POST'])
@admin_required
def reevaluate(task_id, user_id, is_best):
	"""Re-evaluate a specific task submission for a user."""
	submissions.reevaluate(task_id, user_id, submissions.BEST if is_best else submissions.LAST)
	return redirect('/task/' + str(task_id))


IMPORT_COLUMNS = ['email', 'username', 'display_name', 'country', 'organization', 'group', 'visibility',
	'can_submit', 'can_change_display_name', 'can_access_api_keys', 'sso_username']
IMPORT_DEFAULTS = {'can_submit': '1', 'can_change_display_name': '1', 'can_access_api_keys': '1', 'sso_username': ''}


@admin_bp.route('/import', methods=['GET', 'POST'])
@admin_required
def admin_import_users():
	"""Batch import users from a CSV file (semicolon separated, the last four columns are optional):
	email;username;display_name;country;organization;group;visibility;can_submit;can_change_display_name;can_access_api_keys;sso_username"""
	if request.method == 'GET':
		return render_template('admin_import.html')

	file = request.files.get('csvFile')
	if file is None:
		return render_template('admin_import.html', errors=['No file uploaded'])
	if file.filename == '':
		return render_template('admin_import.html', errors=['No file selected'])
	if not file.filename.endswith('.csv'):
		return render_template('admin_import.html', errors=['File must be a CSV file'])

	try:
		stream = io.StringIO(file.stream.read().decode("UTF8"), newline=None)
	except UnicodeDecodeError:
		return render_template('admin_import.html', errors=['The file is not UTF-8 text'])

	rows = []
	for row_num, row in enumerate(csv.reader(stream, delimiter=';'), start=1):
		if not row or all(cell.strip() == '' for cell in row):
			continue
		if not 7 <= len(row) <= len(IMPORT_COLUMNS):
			return render_template('admin_import.html',
				errors=[f'Line {row_num}: Invalid format - expected 7-11 columns (semicolon-separated), got {len(row)}'])
		values = dict(IMPORT_DEFAULTS)
		values.update({name: cell.strip() for name, cell in zip(IMPORT_COLUMNS, row)})
		rows.append(values)

	if not rows:
		return render_template('admin_import.html', errors=['CSV file is empty'])

	if 'dryRun' in request.form:
		errors = user_import.validate(rows)
		if errors:
			return render_template('admin_import.html', errors=errors)
		return render_template('admin_import.html', info={
			'message': 'DRY RUN: Validation passed - no users were imported',
			'count': len(rows),
			'users': rows})

	imported, errors = user_import.import_users(rows)
	if errors:
		return render_template('admin_import.html', errors=errors)
	return render_template('admin_import.html', success={'count': len(imported), 'users': imported})


@admin_bp.route('/statistics')
@admin_required
def admin_statistics():
	"""Submission statistics page."""
	username_filter = request.args.get('username', '').strip()
	organization_filter = request.args.get('organization', '').strip()
	group_filter = request.args.get('group', '').strip()
	task_filter = request.args.get('task', '').strip()
	order_by = request.args.get('order', 'desc')

	stats = statistics.submission_statistics(username=username_filter, organization=organization_filter,
		group=group_filter, task=task_filter, ascending=order_by == 'asc')

	return render_template('admin_statistics.html',
		sessions=session,
		stats=stats,
		total_submissions=sum(stat.submission_count for stat in stats),
		total_users=len({stat.username for stat in stats}),
		total_tasks=len({stat.task_name for stat in stats}),
		username_filter=username_filter,
		organization_filter=organization_filter,
		group_filter=group_filter,
		task_filter=task_filter,
		order_by=order_by
	)


@admin_bp.route('/scoreboards')
@admin_required
def scoreboards():
	"""Display all available group and organization scoreboards."""
	return render_template('admin_scoreboards.html', sessions=session, groups=users.groups(),
		organizations=users.organizations())


# --- evaluation queue --------------------------------------------------------------------------

@admin_bp.route('/queue')
@admin_required
def queue_dashboard():
	"""Pending and running evaluations, evaluator processes, recent internal errors."""
	return render_template('admin_queue.html', sessions=session, queue=submissions.queue_overview(),
		tasks=tasks.all_tasks(include_unavailable=True), message=request.args.get('message'))


@admin_bp.route('/queue/reevaluate-task/', methods=['POST'])
@admin_required
def reevaluate_task():
	"""Evaluate every user's best (or last) source of a task again, e.g. after its testcases changed."""
	task = tasks.get(request.form.get('task_id', type=int), include_unavailable=True)
	if task is None:
		return render_template('404.html'), 404
	queued, skipped = submissions.reevaluate_task(task.id)
	message = f'{task.name}: {queued} submissions queued'
	if skipped:
		message += f', {skipped} users skipped (their newest upload is still waiting and uses the current task file)'
	return redirect('/admin/queue?' + urlencode({'message': message}))


@admin_bp.route('/queue/retry-errors/', methods=['POST'])
@admin_required
def retry_errors():
	"""Evaluate again the last submissions that ended with an internal evaluator error."""
	count = submissions.retry_internal_errors(tasks.valid_id(request.form.get('task_id', '')))
	return redirect('/admin/queue?' + urlencode({'message': f'{count} submissions queued again'}))


# --- grading export ----------------------------------------------------------------------------

def _csv_cell(value):
	"""Spreadsheets run cells starting with = + - @ as formulas; user-chosen names are neutralized."""
	if value is None:
		return ''
	if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r'):
		return "'" + value
	return value


@admin_bp.route('/export.csv')
@admin_required
def export_results():
	"""Best results for grading: one row per user and task, with the scoreboard points (ranked
	among the exported users: the selected group or organization, without hidden users)."""
	task_id = tasks.valid_id(request.args.get('task', ''))
	group = request.args.get('group', '').strip() or None
	organization = request.args.get('organization', '').strip() or None
	include_hidden = request.args.get('hidden') == '1'
	rows = submissions.export_rows([task_id] if task_id else None, include_hidden, group, organization)

	by_task = {}
	for row in rows:
		by_task.setdefault(row[0], []).append(row)
	out = io.StringIO()
	writer = csv.writer(out)
	writer.writerow(['task_id', 'task', 'username', 'display_name', 'organization', 'group', 'best_score',
		'points', 'best_uploaded_utc', 'submissions'])
	for task_rows in by_task.values():
		# util.score_task ranks [(username, score, user)] by score
		points = {r[0]: r[3] for r in util.score_task([(row[2], row[6], None) for row in task_rows])}
		for task_id_, task_name, username, display_name, org, grp, score, uploaded, count in task_rows:
			writer.writerow([task_id_, _csv_cell(task_name), _csv_cell(username), _csv_cell(display_name),
				_csv_cell(org), _csv_cell(grp), score, points.get(username, 0),
				uploaded.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'), count or 0])
	name = 'results' + (f'_task{task_id}' if task_id else '') + (f'_{re.sub(r"[^A-Za-z0-9_-]", "_", group)}' if group else '')
	response = Response(out.getvalue(), mimetype='text/csv')
	response.headers['Content-Disposition'] = f'attachment; filename={name}.csv'
	return response


# --- tasks -------------------------------------------------------------------------------------

@admin_bp.route('/tasks')
@admin_required
def admin_tasks():
	"""Task management page."""
	return render_template('admin_tasks.html', sessions=session, tasks=tasks.all_tasks(include_unavailable=True))


@admin_bp.route('/reorder/<string:order>/', methods=['POST'])
@admin_required
def reorder(order):
	try:
		task_ids = [int(task_id) for task_id in order.split(';') if task_id]
		if any(tasks.valid_id(task_id) is None for task_id in task_ids):
			raise ValueError(order)
	except ValueError:
		return render_template('400.html'), 400
	tasks.reorder(task_ids)
	return redirect('/admin/tasks')


@admin_bp.route('/rename/<int:id>/<string:name>', methods=['POST'])
@admin_required
def rename(id, name):
	if not tasks.rename(id, name):
		return render_template('400.html'), 400
	return redirect('/admin/tasks')


@admin_bp.route('/repath/<int:id>/<string:name>', methods=['POST'])
@admin_required
def repath(id, name):
	tasks.set_path(id, name)
	return redirect('/admin/tasks')


@admin_bp.route('/available/<int:id>/<int:available>', methods=['POST'])
@admin_required
def change_available(id, available):
	tasks.set_available(id, available != 0)
	return redirect('/admin/tasks')


@admin_bp.route('/new/<string:path>/', methods=['POST'])
@admin_required
def new_task(path):
	tasks.create(path)
	return redirect('/admin/tasks')


@admin_bp.route('/editor')
@admin_required
@recent_login_required
def task_editor():
	"""Task editor page."""
	return render_template('admin_editor.html', sessions=session, tasks=tasks.all_tasks(include_unavailable=True),
		user_theme=users.setting(session['user_id'], 'editor_theme'))


@admin_bp.route('/editor/load/<int:task_id>')
@admin_required
def load_task_file(task_id):
	task = tasks.get(task_id, include_unavailable=True)
	if task is None:
		return jsonify({'error': 'Task not found'}), 404
	path = task_files.path_of(task.path)
	try:
		with open(path, encoding='utf-8') as f:
			return jsonify({'content': f.read(), 'filepath': path})
	except OSError as e:
		return jsonify({'error': e.strerror}), 500
	except UnicodeDecodeError:
		return jsonify({'error': 'The file is not UTF-8 text'}), 500


@admin_bp.route('/editor/save/<int:task_id>', methods=['POST'])
@admin_required
@recent_login_required
def save_task_file(task_id):
	"""Save a task file; invalid files are refused (they would make the task unavailable)."""
	task = tasks.get(task_id, include_unavailable=True)
	if task is None:
		return jsonify({'error': 'Task not found'}), 404
	content = task_files.normalize_newlines(request.form.get('content', ''))
	problems = task_files.check_text(content)
	if problems:
		return jsonify({'error': 'The task file is invalid:\n' + '\n'.join(problems)}), 400
	try:
		_write_atomically(task_files.path_of(task.path), content)
	except OSError as e:
		return jsonify({'error': e.strerror}), 500
	return jsonify({'success': True, 'message': 'File saved successfully'})


@admin_bp.route('/editor/check', methods=['POST'])
@admin_required
def check_task_file():
	"""Validate a task file without saving it, with a preview of its description."""
	content = task_files.normalize_newlines(request.form.get('content', ''))
	problems = task_files.check_text(content)
	if problems:
		return jsonify({'valid': False, 'errors': problems})
	data = toml.loads(content)
	task = data['task']
	start, end = task_files.submission_window(data)
	return jsonify({
		'valid': True,
		'name': task['name'],
		'description_html': markdown(task.get('description') or '', extensions=['codehilite']),
		'testcases': [{'name': t['name'], 'private': bool(t.get('private'))} for t in data['testcases']],
		'scoring_testcase': data['score']['testcase'],
		'language': 'C' if task.get('c_solution') else 'assembly',
		'template': task.get('template'),
		'template_exists': bool(task.get('template')) and os.path.isfile(_template_path(task['template'])),
		'submit_start': start.isoformat() if start else None,
		'submit_end': end.isoformat() if end else None,
	})


@admin_bp.route('/editor/test/<int:task_id>', methods=['POST'])
@admin_required
def test_solution(task_id):
	"""Evaluate a solution with the saved task file, as the administrator's own submission. Deadlines
	and the global submission switch do not apply (testing before a task opens); the size limit does."""
	task = tasks.get(task_id, include_unavailable=True)
	if task is None:
		return jsonify({'error': 'Task not found'}), 404
	task_data = task_files.load(task.path)
	if task_data is None:
		return jsonify({'error': 'The saved task file is invalid, save a valid one first'}), 400
	code = task_files.normalize_newlines(request.form.get('code', ''))
	if not code.strip():
		return jsonify({'error': 'The solution is empty'}), 400
	limit = submission_policy.source_limit(task_data)
	if len(code.encode('utf-8')) > limit:
		return jsonify({'error': f'The solution is too large (maximum is {limit} bytes)'}), 413
	submission_id = submissions.submit(session['user_id'], task_id, code)
	return jsonify({'submission_id': submission_id})


@admin_bp.route('/editor/template/<int:task_id>')
@admin_required
def task_template_code(task_id):
	"""The task's starting code (to begin a test solution from)."""
	task = tasks.get(task_id, include_unavailable=True)
	task_data = task_files.load(task.path) if task else None
	if task_data is None:
		return jsonify({'error': 'Task not found or its file is invalid'}), 404
	return jsonify({'code': task_files.template_code(task_data)})


# --- templates ---------------------------------------------------------------------------------

def _template_path(filename):
	"""A file directly in TEMPLATES_DIR (no directories)."""
	return os.path.join(settings.templates_dir(), os.path.basename(filename))


@admin_bp.route('/templates')
@admin_required
@recent_login_required
def templates_editor():
	"""Templates editor page."""
	templates = sorted(os.path.basename(p) for p in glob.glob(os.path.join(settings.templates_dir(), '*'))
		if os.path.isfile(p))
	return render_template('admin_templates.html', sessions=session, templates=templates,
		user_theme=users.setting(session['user_id'], 'editor_theme'))


@admin_bp.route('/templates/load/<path:filename>')
@admin_required
def load_template_file(filename):
	path = _template_path(filename)
	if not os.path.isfile(path):
		return jsonify({'error': 'Template not found'}), 404
	try:
		with open(path, encoding='utf-8') as f:
			return jsonify({'content': f.read(), 'filepath': path})
	except OSError as e:
		return jsonify({'error': e.strerror}), 500
	except UnicodeDecodeError:
		return jsonify({'error': 'The file is not UTF-8 text'}), 500


@admin_bp.route('/templates/save/<path:filename>', methods=['POST'])
@admin_required
@recent_login_required
def save_template_file(filename):
	try:
		_write_atomically(_template_path(filename), task_files.normalize_newlines(request.form.get('content', '')))
	except OSError as e:
		return jsonify({'error': e.strerror}), 500
	return jsonify({'success': True, 'message': 'File saved successfully'})


@admin_bp.route('/templates/create', methods=['POST'])
@admin_required
@recent_login_required
def create_template_file():
	filename = os.path.basename(request.form.get('filename', '').strip())
	if not filename:
		return jsonify({'error': 'Filename is required'}), 400
	if not filename.endswith('.S') and not filename.endswith('.c'):
		return jsonify({'error': 'Template must have .S or .c extension'}), 400
	path = _template_path(filename)
	if os.path.exists(path):
		return jsonify({'error': 'File already exists'}), 400
	try:
		_write_atomically(path, '')
	except OSError as e:
		return jsonify({'error': e.strerror}), 500
	return jsonify({'success': True, 'message': 'File created successfully', 'filename': filename})


# --- admin API keys ----------------------------------------------------------------------------

def _render_api_keys(new_key=None):
	"""The key list; a newly created key is shown only this once."""
	return render_template('admin_apikeys.html', sessions=session, api_keys=api_keys.all_keys(), new_key=new_key)


@admin_bp.route('/apikeys', methods=['GET'])
@admin_required
@recent_login_required
def admin_api_keys():
	return _render_api_keys()


@admin_bp.route('/apikeys/create', methods=['POST'])
@admin_required
@recent_login_required
def create_api_key():
	"""Generate a new API key; only its hash is stored, the key is shown in this response only."""
	return _render_api_keys(api_keys.create(session['user_id'], _clean_description(request.form.get('description'))))


@admin_bp.route('/apikeys/delete/<int:key_id>', methods=['POST'])
@admin_required
def delete_api_key(key_id):
	api_keys.remove(key_id)
	return redirect('/admin/apikeys')


@admin_bp.route('/apikeys/toggle/<int:key_id>', methods=['POST'])
@admin_required
def toggle_api_key_status(key_id):
	api_keys.toggle(key_id)
	return redirect('/admin/apikeys')


@admin_bp.route('/apikeys/description/<int:key_id>', methods=['POST'])
@admin_required
def update_api_key_description(key_id):
	api_keys.describe(key_id, _clean_description(request.form.get('description')))
	return redirect('/admin/apikeys')
