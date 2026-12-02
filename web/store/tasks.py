"""The task list (the task definitions themselves are TOML files, see task_files.py)."""

import os
import re
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from webeval_common import database
from webeval_common.models import Task


def all_tasks(include_unavailable=False) -> list[Task]:
	query = select(Task).order_by(Task.sequence, Task.id)
	if not include_unavailable:
		query = query.where(Task.available.is_(True))
	with database.transaction() as s:
		return list(s.scalars(query))


# ids are PostgreSQL integers; a larger number from a URL or a form is no task (not a database error)
MAX_ID = 2**31 - 1


def valid_id(task_id) -> Optional[int]:
	"""The task id as an int, None unless it is a whole number in the range of database ids."""
	if isinstance(task_id, bool):
		return None
	if isinstance(task_id, str):
		if not re.fullmatch(r"[0-9]{1,10}", task_id.strip()):
			return None
	elif not isinstance(task_id, int):
		return None
	task_id = int(task_id)
	return task_id if 0 <= task_id <= MAX_ID else None


def get(task_id, include_unavailable=False) -> Optional[Task]:
	"""A task; unavailable tasks only with include_unavailable (administrators)."""
	task_id = valid_id(task_id)
	if task_id is None:
		return None
	with database.transaction() as s:
		task = s.get(Task, task_id)
	if task is None or not (task.available or include_unavailable):
		return None
	return task


def reorder(task_ids):
	"""Give the tasks the order of task_ids."""
	with database.transaction() as s:
		for position, task_id in enumerate(task_ids, start=1):
			s.execute(update(Task).where(Task.id == int(task_id)).values(sequence=position))


def rename(task_id, name) -> bool:
	"""False when the name is empty, too long or another task's name (names are unique)."""
	name = (name or "").strip()
	if not name or len(name) > 255:
		return False
	try:
		with database.transaction() as s:
			s.execute(update(Task).where(Task.id == task_id).values(name=name))
		return True
	except IntegrityError:
		return False


def set_path(task_id, path):
	"""Task files live in TASKS_DIR, only their file name is stored."""
	with database.transaction() as s:
		s.execute(update(Task).where(Task.id == task_id).values(path=os.path.basename(path)))


def set_available(task_id, available: bool):
	with database.transaction() as s:
		s.execute(update(Task).where(Task.id == task_id).values(available=bool(available)))


def create(path) -> int:
	"""A new task at the end of the list, named after its file until renamed."""
	path = os.path.basename(path)
	with database.transaction() as s:
		sequence = s.scalar(select(func.coalesce(func.max(Task.sequence), 0) + 1))
		next_id = s.scalar(select(func.coalesce(func.max(Task.id), 0) + 1))
		task = Task(id=next_id, name=path, path=path, available=True, sequence=sequence)
		s.add(task)
		s.flush()
		return task.id
