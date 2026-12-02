import os
import hmac
import json
import hashlib
import toml
import requests
from store import users
import submission_policy
from ratelimit import limiter, API_LIMIT
from flask import Blueprint, request, jsonify, current_app
import settings
import urllib.parse

git_bp = Blueprint('git', __name__)
limiter.limit(API_LIMIT)(git_bp)

FETCH_TIMEOUT = (5, 10) # connect, read seconds

def load_mapping(config_dir):
	"""Read CONFIG_DIR/git_mapping.toml (project -> user mapping, tasks, tokens); {} if missing or invalid."""
	path = os.path.join(config_dir, 'git_mapping.toml')

	if not os.path.exists(path):
		print(f" [GIT] Warning: Configuration file not found at {path}")
		return {}
	try:
		with open(path) as f:
			mapping = toml.load(f)
		print(f" [GIT] Loaded mapping from {path}")
		return mapping
	except Exception as e:
		print(f" [GIT] Error loading mapping: {e}")
		return {}

def init_git(app):
	app.extensions['git_mapping'] = load_mapping(app.config['CONFIG_DIR'])

def mapping():
	return current_app.extensions.get('git_mapping', {})

def verify_signature(req):
	secret = settings.get('GIT_WEBHOOK_SECRET')
	if not secret:
		print(" [GIT] Error: GIT_WEBHOOK_SECRET not set in .env")
		return False

	gh_signature = req.headers.get('X-Hub-Signature-256')
	if gh_signature:
		expected_signature = 'sha256=' + hmac.new(
			key=secret.encode('utf-8'),
			msg=req.get_data(),
			digestmod=hashlib.sha256
		).hexdigest()
		if hmac.compare_digest(gh_signature, expected_signature):
			return True

	gl_token = req.headers.get('X-Gitlab-Token')
	if gl_token:
		if hmac.compare_digest(gl_token.encode('utf-8'), secret.encode('utf-8')):
			return True

	return False

def get_task_id_for_path(file_path):
	tasks = mapping().get('tasks', [])

	for task in tasks:
		if task['path'] == file_path:
			return task['task_id']

	return None

def get_token(namespace):
	for t in mapping().get('tokens', []):
		if t.get("name") == namespace:
			return t.get("token")
	return None

def auth_headers(url, token):
	if "gitlab" in url:
		return {'Authorization': f"Bearer {token}", 'PRIVATE-TOKEN': token or ''}
	return {'Authorization': f"token {settings.get('GITHUB_TOKEN')}"}

def http_get(url, token, max_bytes):
	"""GET with timeouts and a hard size limit. Returns the body as text or None."""
	try:
		with requests.get(url, headers=auth_headers(url, token), timeout=FETCH_TIMEOUT, stream=True) as response:
			if response.status_code != 200:
				print(f" [GIT] Failed to fetch {url}: HTTP {response.status_code}")
				return None

			body = b''
			for chunk in response.iter_content(chunk_size=16384):
				body += chunk
				if len(body) > max_bytes:
					print(f" [GIT] Response from {url} exceeds {max_bytes} bytes")
					return None

			return body.decode('utf-8', errors='replace')
	except requests.RequestException as e:
		print(f" [GIT] Error fetching {url}: {e}")
		return None

def resolve_project(data):
	"""Map the pushing project to a WebEval user using only the immutable project id.

	Returns (username, project_id, repo_full_name, token) or None. Either an explicit
	[[projects]] allowlist is used, or the project is looked up at the provider and must
	belong to the configured [org] namespace; the payload's repository name is never trusted."""
	project_data = data.get('project') if isinstance(data.get('project'), dict) else {}
	repo_data = data.get('repository') if isinstance(data.get('repository'), dict) else {}
	project_id = data.get('project_id') or project_data.get('id') or repo_data.get('id')

	if not isinstance(project_id, int):
		return None

	org = mapping().get('org', {})
	projects = mapping().get('projects', [])

	if projects:
		for p in projects:
			if p.get('project_id') == project_id:
				namespace = p.get('namespace', org.get('namespace'))
				return (p['username'], project_id, p.get('repo_full_name'), get_token(namespace))
		return None

	namespace = org.get('namespace')
	api_template = mapping().get('config', {}).get('project_api_url')
	if not namespace or not api_template:
		print(" [GIT] Error: neither [[projects]] nor [org] namespace + [config] project_api_url configured")
		return None

	token = get_token(namespace)
	body = http_get(api_template.format(project_id=project_id), token, 1024 * 1024)
	if body is None:
		return None

	try:
		project = json.loads(body)
	except ValueError:
		return None

	if (project.get('namespace') or {}).get('full_path') != namespace or not project.get('path'):
		print(f" [GIT] Project {project_id} is not in namespace {namespace}")
		return None

	return (f"{project['path']}{org.get('postfix', '')}", project_id, project.get('path_with_namespace'), token)

def fetch_file_content(repo_full_name, commit_sha, file_path, project_id, token):
	template = mapping().get('config', {}).get('url_template')

	if not template:
		print(" [GIT] Error: 'url_template' missing in git_mapping.toml")
		return None

	url = template.format(
		repo_full_name=repo_full_name,
		commit_sha=urllib.parse.quote(commit_sha, safe=''),
		file_path=file_path,
		project_id=project_id,
		encoded_path=urllib.parse.quote(file_path, safe='')
	)

	# the policy applies the task's own (smaller or equal) limit afterwards
	return http_get(url, token, settings.get('MAX_CONTENT_LENGTH'))

def process_submission_logic(username, task_id, code):
	try:
		user_id = users.id_by_username(username)
		if not user_id:
			return False, f'User {username} not found'

		# same checks as every other submission path (switch, user state, task, deadlines, size, quota)
		submission_policy.submit(user_id, task_id, code)
		return True, "Submission successful"

	except submission_policy.SubmissionRejected as e:
		return False, e.message
	except Exception as e:
		print(f" [GIT] Error submitting for {username}: {e}")
		return False, "Server error"

@git_bp.route('/webhook', methods=['POST'])
def handle_webhook():
	# authenticate before anything else happens
	if not verify_signature(request):
		return jsonify({'error': 'Invalid signature or secret not configured'}), 401

	data = request.get_json(silent=True)
	if not isinstance(data, dict) or not data:
		return jsonify({'message': 'No JSON data'}), 400

	if not isinstance(data.get('commits'), list):
		return jsonify({'message': 'Event ignored (not a push)'}), 200

	commit_sha = data.get('after')
	if not isinstance(commit_sha, str) or not commit_sha.strip('0'):
		return jsonify({'message': 'Event ignored (no head commit)'}), 200

	resolved = resolve_project(data)
	if resolved is None:
		return jsonify({'error': 'Project is not allowed to submit'}), 403

	username, project_id, repo_full_name, token = resolved

	# evaluate only the state at the pushed head, once per changed task file
	changed_files = []
	for commit in data['commits']:
		if not isinstance(commit, dict):
			continue
		paths = (commit.get('added') or []) + (commit.get('modified') or [])
		for file_path in paths:
			if isinstance(file_path, str) and file_path not in changed_files and get_task_id_for_path(file_path):
				changed_files.append(file_path)

	results = []

	for file_path in changed_files:
		task_id = get_task_id_for_path(file_path)
		print(f" [GIT] Processing {file_path} for user {username} (Task {task_id})")

		code_content = fetch_file_content(repo_full_name, commit_sha, file_path, project_id, token)

		if code_content:
			success, msg = process_submission_logic(username, task_id, code_content)
			results.append({
				'file': file_path,
				'task_id': task_id,
				'status': 'success' if success else 'error',
				'message': msg
			})
		else:
			results.append({
				'file': file_path,
				'status': 'error',
				'message': 'Failed to fetch file content'
			})

	return jsonify({
		'status': 'processed',
		'username': username,
		'results': results
	}), 200
