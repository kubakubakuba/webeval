"""Helpers for building test data and driving the web application like a browser."""

import re

from sqlalchemy import text

from webeval_common import database

DEFAULT_PASSWORD = "correct-horse-1"


def sql(query, **params):
	"""Run one statement in its own transaction; returns all rows for SELECT/RETURNING."""
	with database.get_engine().begin() as conn:
		result = conn.execute(text(query), params)
		return result.fetchall() if result.returns_rows else None


def sql_value(query, **params):
	rows = sql(query, **params)
	return rows[0][0] if rows else None


def create_user(username, password=DEFAULT_PASSWORD, email=None, admin=False, verified=True,
		can_submit=True, **columns):
	import passwords
	values = dict(
		username=username,
		password=passwords.hash_password(password) if password is not None else "!",
		email=passwords.hash_email(email or f"{username}@example.com"),
		salt="",
		admin=admin,
		verified=verified,
		can_submit=can_submit,
	)
	values.update(columns)
	names = ", ".join(f'"{k}"' for k in values)
	params = ", ".join(f":{k}" for k in values)
	return str(sql_value(f"INSERT INTO users ({names}) VALUES ({params}) RETURNING id", **values))


def create_task(task_id, path, name=None, available=True, sequence=None):
	sql("INSERT INTO tasks (id, name, path, available, sequence) VALUES (:id, :name, :path, :available, :seq)",
		id=task_id, name=name or path, path=path, available=available, seq=sequence or task_id)
	return task_id


def csrf_token(client, path="/login"):
	html = client.get(path).get_data(as_text=True)
	match = re.search(r'name="csrf-token" content="([^"]+)"', html)
	assert match, f"no CSRF token on {path}"
	return match.group(1)


def post(client, path, data=None, page="/login", **kwargs):
	"""POST like the browser does: with the CSRF token of the session."""
	data = dict(data or {})
	data["csrf_token"] = csrf_token(client, page)
	return client.post(path, data=data, **kwargs)


def login(client, username, password=DEFAULT_PASSWORD):
	return post(client, "/login", {"username": username, "password": password})


def is_logged_in(client):
	return client.get("/profile/").status_code == 200


def code_parts(code):
	"""The four verification inputs of the forms (2 characters each)."""
	return {f"verification{i}": code[2 * i:2 * i + 2] for i in range(4)}


def code_from_mail(message):
	"""The 8 character code in a verification / reset email."""
	cells = re.findall(r"font-size: 24px;'>([A-Z0-9]{2})</td>", message.html)
	assert len(cells) == 4, message.html
	return "".join(cells)
