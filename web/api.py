from flask import Blueprint, request, current_app
from werkzeug.exceptions import HTTPException
from datetime import datetime, timezone
from auth import api_key_required, user_api_key_required
import submission_policy
import task_files
from ratelimit import limiter, API_LIMIT, SUBMIT_LIMIT
from store import submissions, tasks, users
from webeval_common.queue import result_code

api_bp = Blueprint('api', __name__, url_prefix='/api')
limiter.limit(API_LIMIT)(api_bp)


@api_bp.route('/submit', methods=['POST'])
@api_key_required
def api_submit():
	try:
		data = request.get_json(silent=True)

		if not isinstance(data, dict) or not data:
			return {'error': 'No JSON object provided'}, 400
		
		username = data.get('username')
		task_id = data.get('task_id')
		code = data.get('code')
		
		if not username or not task_id or not code:
			return {'error': 'Missing required fields: username, task_id, code'}, 400
		
		# Get user ID from username
		user_id = users.id_by_username(username)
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
			'timestamp': datetime.now(timezone.utc).isoformat()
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
		tasks_list = [{'id': task.id, 'name': task.name} for task in tasks.all_tasks()]
		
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
		task = tasks.get(task_id, include_unavailable=users.is_admin(user_id))
		task_data = task_files.load(task.path) if task else None
		if task_data is None:
			return {'error': f'Task {task_id} not found or not available'}, 404

		task_name = task.name
		task_info = task_data['task']
		template_code = task_files.template_code(task_data) or None

		# the user's last and best submission (score only for accepted solutions)
		last, best = submissions.last_and_best(user_id, task_id)
		
		return {
			'success': True,
			'task_id': task_id,
			'task_name': task_name,
			'description': task_info.get('description'),
			'start_date': task_info.get('submit_start'),
			'end_date': task_info.get('submit_end'),
			'is_c_solution': task_info.get('c_solution', False),
			'template_code': template_code,
			'score_last': last.score if last else None,
			'score_best': best.score if best else None,
			'result_last': result_code(last),
			'submission_last': last.file if last else None,
			'submission_best': best.file if best else None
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
		data = request.get_json(silent=True)

		if not isinstance(data, dict) or not data:
			return {'error': 'No JSON object provided'}, 400
		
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
			'timestamp': datetime.now(timezone.utc).isoformat()
		}, 201
		
	except HTTPException:
		raise
	except Exception as e:
		current_app.logger.exception('API request failed')
		return {'error': 'Server error'}, 500
