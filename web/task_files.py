"""Task definition files (TOML in TASKS_DIR): loading, validation and a per-process cache.

A file is parsed once and reused while its modification time and size stay the same. Invalid
files are reported by validate() when an administrator saves them, and load() returns None for
them, so a broken task is unavailable instead of failing in the middle of a request.
"""

import copy
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Optional

import toml

import settings

log = logging.getLogger(__name__)

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"	# submit_start / submit_end, UTC

_cache = {}
_cache_lock = threading.Lock()


def path_of(task_path) -> str:
	"""The file of a tasks.path value; task files always live in TASKS_DIR."""
	return os.path.join(settings.tasks_dir(), os.path.basename(task_path))


def load(task_path) -> Optional[dict]:
	"""The parsed task file (a private copy), or None when it is missing or invalid."""
	if not task_path:
		return None
	path = path_of(task_path)
	try:
		stat = os.stat(path)
	except OSError:
		return None
	key = (stat.st_mtime_ns, stat.st_size)

	with _cache_lock:
		cached = _cache.get(path)
	if cached is None or cached[0] != key:
		try:
			with open(path, encoding='utf-8') as f:
				data = toml.load(f)
		except (OSError, toml.TomlDecodeError, ValueError) as e:	# UnicodeDecodeError is a ValueError
			log.warning("task file %s cannot be parsed: %s", path, e)
			data = None
		if data is not None:
			errors = validate(data)
			if errors:
				log.warning("task file %s is invalid: %s", path, "; ".join(errors))
				data = None
		cached = (key, data)
		with _cache_lock:
			_cache[path] = cached
	return copy.deepcopy(cached[1])


def normalize_newlines(text) -> str:
	"""Browsers send form text with CRLF line ends; the toml parser misreads CRLF after a
	multi-line string, and the files are kept with LF."""
	return text.replace("\r\n", "\n").replace("\r", "\n")


# testcase switches and the data each one needs
FLAG_DATA = {
	"do_compare_registers": "reference_regs",
	"do_compare_memory": "reference_mem",
	"do_set_starting_memory": "starting_mem",
	"do_compare_uart": "reference_uart",
	"do_set_input_uart": "input_uart",
}


def check_text(text) -> list[str]:
	"""Problems of a task file's content (empty list when it is fine), e.g. before saving it."""
	try:
		data = toml.loads(normalize_newlines(text))
	except (toml.TomlDecodeError, ValueError) as e:
		return [f"not valid TOML: {e}"]
	return validate(data)


def _type_name(types):
	names = {str: "a string", int: "an integer", bool: "true or false", list: "a list", dict: "a table"}
	return " or ".join(names.get(t, t.__name__) for t in (types if isinstance(types, tuple) else (types,)))


def validate(data) -> list[str]:
	"""Structure checks of a task file (the parts the web application and the evaluator rely on)."""
	errors = []

	def check(table, key, types, where, required=False):
		value = table.get(key) if isinstance(table, dict) else None
		if value is None:
			if required:
				errors.append(f"{where}.{key} is missing")
			return None
		# bool is an int in Python, an integer field must not accept true/false
		if not isinstance(value, types) or (isinstance(value, bool) and bool not in (types if isinstance(types, tuple) else (types,))):
			errors.append(f"{where}.{key} must be {_type_name(types)}")
			return None
		return value

	def table(key, required=False):
		value = data.get(key)
		if value is None:
			if required:
				errors.append(f"[{key}] is missing")
			return {}
		if not isinstance(value, dict):
			errors.append(f"[{key}] must be a table")
			return {}
		return value

	task = table("task", required=True)
	check(task, "name", str, "task", required=True)
	check(task, "description", str, "task")
	check(task, "template", str, "task")
	check(task, "c_solution", bool, "task")
	check(task, "scoring_expression", str, "task")
	check(task, "cache_max_size", int, "task")
	limit = check(task, "max_source_bytes", int, "task")
	if limit is not None and limit <= 0:
		errors.append("task.max_source_bytes must be positive")
	for key in ("submit_start", "submit_end", "scoreboard_freeze", "scoreboard_unfreeze"):
		value = check(task, key, str, "task")
		if value is not None:
			try:
				datetime.strptime(value, TIME_FORMAT)
			except ValueError:
				errors.append(f"task.{key} must look like 2026-01-31T23:59:59Z (UTC)")

	check(table("arguments", required=True), "run", str, "arguments", required=True)

	score = table("score", required=True)
	check(score, "description", str, "score")
	scoring_testcase = check(score, "testcase", str, "score", required=True)

	preprocessor = table("preprocessor")
	for name, expression in preprocessor.items():
		if not isinstance(expression, str):
			errors.append(f"preprocessor.{name} must be a string (a Python expression)")

	make = table("make")
	check(make, "Makefile", str, "make")

	for key in ("files", "inputs"):
		if key in data and not (isinstance(data[key], list) and all(isinstance(x, dict) for x in data[key])):
			errors.append(f"[[{key}]] must be a list of tables")
	for i, f in enumerate(data.get("files") or [] if isinstance(data.get("files"), list) else []):
		if isinstance(f, dict):
			check(f, "name", str, f"files[{i}]", required=True)
			check(f, "code", str, f"files[{i}]", required=True)

	testcases = data.get("testcases")
	if not isinstance(testcases, list) or not testcases or not all(isinstance(t, dict) for t in testcases):
		errors.append("[[testcases]] are missing")
		testcases = []
	names = []
	for i, testcase in enumerate(testcases):
		where = f"testcases[{i}]"
		names.append(check(testcase, "name", str, where, required=True))
		check(testcase, "private", bool, where)
		for key in ("reference_regs", "reference_mem", "starting_mem", "reference_uart", "input_uart"):
			value = testcase.get(key)
			if value is not None and not (isinstance(value, list) and value and isinstance(value[0], dict)):
				errors.append(f"{where}.{key} must be a list of tables ([[testcases.{key}]])")
		# the evaluator reads the data of every enabled check
		for flag, key in FLAG_DATA.items():
			if isinstance(testcase, dict) and testcase.get(flag) and testcase.get(key) is None:
				errors.append(f"{where}.{flag} is set but [[testcases.{key}]] is missing")
	if len([n for n in names if n]) != len({n for n in names if n}):
		errors.append("testcase names must be unique")
	if scoring_testcase and testcases and scoring_testcase not in names:
		errors.append(f"score.testcase {scoring_testcase!r} is not the name of a testcase")

	return errors


def submission_window(data):
	"""(start, end) as aware UTC datetimes or None."""
	task = data.get("task", {})

	def parse(value):
		return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc) if value else None
	return parse(task.get("submit_start")), parse(task.get("submit_end"))


def scoreboard_frozen_at(data, now=None):
	"""The freeze time while the task's scoreboard is frozen, else None. From task.scoreboard_freeze
	until task.scoreboard_unfreeze (if set), students see the results uploaded before the freeze."""
	task = data.get("task", {}) if data else {}

	def parse(value):
		return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc) if value else None
	freeze, unfreeze = parse(task.get("scoreboard_freeze")), parse(task.get("scoreboard_unfreeze"))
	now = now or datetime.now(timezone.utc)
	if freeze and now >= freeze and not (unfreeze and now >= unfreeze):
		return freeze
	return None


def deadline_info(data):
	"""('opens' | 'closes', time left) for a task with a submission window, else None."""
	start, end = submission_window(data)
	now = datetime.now(timezone.utc)
	if start and now < start:
		return ("opens", start - now)
	if end and now < end:
		return ("closes", end - now)
	return None


def template_code(data) -> str:
	"""The starting code of the task's editor: task.template, a file in TEMPLATES_DIR."""
	template = (data.get("task") or {}).get("template")
	if not template:
		return ""
	path = os.path.join(settings.templates_dir(), os.path.basename(template))
	try:
		with open(path, encoding='utf-8', errors='replace') as f:
			return f.read()
	except OSError:
		return ""
