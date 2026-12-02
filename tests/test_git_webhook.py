"""GitLab / GitHub push webhook (web/git.py)."""

import hashlib
import hmac
import json

import pytest

import git
from helpers import create_task, create_user, sql, sql_value

pytestmark = pytest.mark.db

SECRET = "webhook-secret"
TASK_FILE = "work/simple-addition/simple-addition.S"
CODE = ".globl _start\n_start:\n\tebreak\n"
HEAD = "a" * 40

MAPPING = {
	"config": {
		"url_template": "https://gitlab.example/api/v4/projects/{project_id}/repository/files/{encoded_path}/raw?ref={commit_sha}",
		"project_api_url": "https://gitlab.example/api/v4/projects/{project_id}",
	},
	"tokens": [{"name": "B252_B0B35APO", "token": "group-token"}],
	"org": {"postfix": ":b252apo", "namespace": "B252_B0B35APO"},
	"tasks": [{"path": TASK_FILE, "task_id": 1}],
}


def push(project_id=101, files=(TASK_FILE,), after=HEAD):
	return {
		"object_kind": "push",
		"project_id": project_id,
		"after": after,
		# repository data in the payload is attacker controlled and must be ignored
		"project": {"id": project_id, "path_with_namespace": "B252_B0B35APO/victim"},
		"commits": [{"id": "1" * 40, "added": [], "modified": list(files)}],
	}


@pytest.fixture
def webhook(app, monkeypatch):
	"""Webhook with a fake GitLab: projects 101 (alice) and 102 (bob, another group)."""
	create_user("alice:b252apo")
	create_user("victim:b252apo")
	create_task(1, "addition.toml")

	requested = []

	def fake_http_get(url, token, max_bytes):
		requested.append((url, token))
		if url.endswith("/projects/101"):
			return json.dumps({"path": "alice", "path_with_namespace": "B252_B0B35APO/alice",
				"namespace": {"full_path": "B252_B0B35APO"}})
		if url.endswith("/projects/102"):
			return json.dumps({"path": "victim", "path_with_namespace": "ELSEWHERE/victim",
				"namespace": {"full_path": "ELSEWHERE"}})
		if "/repository/files/" in url:
			return CODE
		return None

	monkeypatch.setattr(git, "http_get", fake_http_get)
	monkeypatch.setitem(app.extensions, "git_mapping", MAPPING)
	return requested


def send(client, payload, secret=SECRET, github=False):
	body = json.dumps(payload).encode()
	if github:
		signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
		headers = {"X-Hub-Signature-256": signature}
	else:
		headers = {"X-Gitlab-Token": secret}
	return client.post("/git/webhook", data=body, headers=headers, content_type="application/json")


def submitted_by():
	return [row[0] for row in sql("SELECT u.username FROM submissions s JOIN users u ON u.id = s.userid")]


def test_push_is_submitted_for_the_project_owner(client, webhook):
	response = send(client, push())
	assert response.status_code == 200, response.get_json()
	assert submitted_by() == ["alice:b252apo"]
	assert sql_value("SELECT file FROM submissions") == CODE
	# the file is fetched at the pushed head commit, with the group token
	assert any(f"ref={HEAD}" in url and token == "group-token" for url, token in webhook)


def test_github_signature(client, webhook):
	assert send(client, push(), github=True).status_code == 200
	assert send(client, push(), secret="wrong", github=True).status_code == 401


def test_wrong_secret_rejected_before_anything_else(client, webhook):
	assert send(client, push(), secret="wrong").status_code == 401
	assert webhook == [] and submitted_by() == []


def test_project_outside_the_group_rejected(client, webhook):
	"""The payload claims to be the victim's repository, the provider says otherwise."""
	assert send(client, push(project_id=102)).status_code == 403
	assert submitted_by() == []


def test_explicit_project_allowlist(client, webhook, app):
	mapping = dict(MAPPING, projects=[{"project_id": 555, "username": "alice:b252apo"}])
	app.extensions["git_mapping"] = mapping
	assert send(client, push(project_id=101)).status_code == 403	# not listed
	assert send(client, push(project_id=555)).status_code == 200
	assert submitted_by() == ["alice:b252apo"]


def test_unmapped_files_and_branch_deletion_ignored(client, webhook):
	assert send(client, push(files=("README.md",))).status_code == 200
	assert send(client, push(after="0" * 40)).status_code == 200
	assert submitted_by() == []


def test_policy_applies_to_git_submissions(client, webhook):
	sql("UPDATE users SET can_submit = false WHERE username = 'alice:b252apo'")
	response = send(client, push())
	assert response.get_json()["results"][0]["status"] == "error"
	assert submitted_by() == []


def test_malformed_payloads_are_rejected_or_ignored(client, webhook):
	for payload in ([1], "push", {"commits": "x"}, {"commits": [1, None]}):
		assert send(client, payload).status_code in (200, 400, 403), payload
	broken = push()
	broken["commits"] = [{"added": None, "modified": [7, TASK_FILE]}]
	broken["project"] = "not-an-object"
	assert send(client, broken).status_code in (200, 403)
