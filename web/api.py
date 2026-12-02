from flask import Blueprint, request, current_app
from werkzeug.exceptions import HTTPException
from datetime import datetime
from auth import api_key_required, user_api_key_required
import db
import submission_policy
from ratelimit import limiter, API_LIMIT, SUBMIT_LIMIT
import os
import toml

TASKS_DIR = None
URL = None

def init_api(tasks_dir, base_url):
	"""Initialize API module with configuration."""
	global TASKS_DIR, URL
	TASKS_DIR = tasks_dir
	URL = base_url

api_bp = Blueprint('api', __name__, url_prefix='/api')
limiter.limit(API_LIMIT)(api_bp)


@api_bp.route('/submit', methods=['POST'])
@api_key_required
def api_submit():
	try:
		data = request.get_json()
		
		if not data:
			return {'error': 'No JSON data provided'}, 400
		
		username = data.get('username')
		task_id = data.get('task_id')
		code = data.get('code')
		
		if not username or not task_id or not code:
			return {'error': 'Missing required fields: username, task_id, code'}, 400
		
		# Get user ID from username
		user_id = db.get_user_id_by_username(username)
		if not user_id:
			return {'error': f'User {username} not found'}, 404

		# same checks as every other submission path (switch, user state, task, deadlines, size, quota)
		try:
			task_name = submission_policy.submit(user_id, task_id, code)
		except submission_policy.SubmissionRejected as e:
			return {'error': e.message}, e.status

		return {
			'success': True,
			'message': 'Submission successful',
			'username': username,
			'task_id': task_id,
			'task_name': task_name,
			'timestamp': datetime.now().isoformat()
		}, 201

	except HTTPException:
		raise
	except Exception as e:
		current_app.logger.exception('API submission failed')
		return {'error': 'Server error'}, 500


# User API endpoints (with user API key authentication)

@api_bp.route('/user/tasks', methods=['GET'])
@user_api_key_required
def user_get_tasks(user_id, username):
	"""
	Get list of available tasks for the authenticated user.
	
	Headers:
	Authorization: Bearer <user_api_key>
	
	Returns list of tasks with id, name, and availability status.
	"""
	try:
		tasks = db.list_tasks()
		
		if not tasks:
			return {'tasks': []}, 200
		
		tasks_list = [{'id': task[0], 'name': task[1]} for task in tasks]
		
		return {
			'success': True,
			'username': username,
			'tasks': tasks_list
		}, 200
		
	except HTTPException:
		raise
	except Exception as e:
		current_app.logger.exception('API request failed')
		return {'error': 'Server error'}, 500


@api_bp.route('/user/task/<int:task_id>', methods=['GET'])
@user_api_key_required
def user_get_task(user_id, username, task_id):
	"""
	Get detailed information about a specific task.
	
	Headers:
	Authorization: Bearer <user_api_key>
	
	Returns task details including description, deadlines, and template code.
	"""
	try:
		# Check if user is admin
		is_admin = db.is_admin_by_id(user_id)
		is_admin = is_admin[0] if is_admin else False
		
		task = db.get_task(task_id, is_admin=is_admin)
		
		if not task:
			return {'error': f'Task {task_id} not found or not available'}, 404
		
		task_name = task[0]
		
		# Read task file
		task_path = db.get_task_path(task_id, is_admin=is_admin)
		if not task_path:
			return {'error': 'Task path not found'}, 404
		
		task_path = os.path.join(TASKS_DIR, os.path.basename(task_path[0]))
		
		if not os.path.exists(task_path):
			return {'error': 'Task file not found'}, 404
		
		with open(task_path) as f:
			task_data = toml.load(f)
		
		task_info = task_data.get('task', {})
		
		# Get template code if available
		template_code = None
		template_path = task_info.get('template')
		if template_path:
			if not os.path.isabs(template_path):
				template_path = os.path.join(os.path.dirname(TASKS_DIR), 'S_templates', os.path.basename(template_path))
			if os.path.exists(template_path):
				with open(template_path) as f:
					template_code = f.read()
		
		# Get user's submissions and scores
		# Query for last_source, best_source, score_last, score_best from results table
		(db_conn, cursor) = db.connect()
		cursor.execute('SELECT last_source, best_source, score_last, score_best FROM results WHERE taskid = %s AND userid = %s', (task_id, user_id))
		result = cursor.fetchone()
		cursor.close()
		db_conn.close()
		
		if result:
			last_code = result[0]
			best_code = result[1]
			score_last = result[2]
			score_best = result[3]
		else:
			last_code = None
			best_code = None
			score_last = None
			score_best = None
		
		return {
			'success': True,
			'task_id': task_id,
			'task_name': task_name,
			'description': task_info.get('description'),
			'start_date': task_info.get('start_date'),
			'end_date': task_info.get('end_date'),
			'is_c_solution': task_info.get('c_solution', False),
			'template_code': template_code,
			'score_last': score_last,
			'score_best': score_best,
			'submission_last': last_code,
			'submission_best': best_code
		}, 200
		
	except HTTPException:
		raise
	except Exception as e:
		current_app.logger.exception('API request failed')
		return {'error': 'Server error'}, 500


@api_bp.route('/user/submit', methods=['POST'])
@limiter.limit(SUBMIT_LIMIT)
@user_api_key_required
def user_submit(user_id, username):
	"""
	Submit code for a task using user API key authentication.
	
	Request body (JSON):
	{
		"task_id": 1,
		"code": "# Assembly or C code here"
	}
	
	Headers:
	Authorization: Bearer <user_api_key>
	
	Example curl:
	curl -X POST {URL}/api/user/submit \\
		-H "Authorization: Bearer <your_user_api_key>" \\
		-H "Content-Type: application/json" \\
		-d '{{"task_id": 1, "code": "..."}}'
	"""
	try:
		data = request.get_json()
		
		if not data:
			return {'error': 'No JSON data provided'}, 400
		
		task_id = data.get('task_id')
		code = data.get('code')
		
		if not task_id or not code:
			return {'error': 'Missing required fields: task_id, code'}, 400
		
		# same checks as every other submission path (switch, user state, task, deadlines, size, quota)
		try:
			task_name = submission_policy.submit(user_id, task_id, code)
		except submission_policy.SubmissionRejected as e:
			return {'error': e.message}, e.status

		return {
			'success': True,
			'message': 'Submission successful',
			'username': username,
			'task_id': task_id,
			'task_name': task_name,
			'timestamp': datetime.now().isoformat()
		}, 201
		
	except HTTPException:
		raise
	except Exception as e:
		current_app.logger.exception('API request failed')
		return {'error': 'Server error'}, 500
