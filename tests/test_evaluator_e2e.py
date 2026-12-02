"""Whole evaluator runs: queue -> sandboxed make / qtrvsim_cli -> submission result (needs the toolchain)."""

import os
import shutil

import pytest

import sandbox
from helpers import create_task, create_user, sql, sql_value

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "tests", "data")


def _missing():
	for tool in ("qtrvsim_cli", "riscv64-unknown-elf-gcc", "make"):
		if shutil.which(tool) is None:
			return f"{tool} not installed"
	try:
		sandbox.check_available()
	except Exception as e:	# noqa: BLE001
		return f"sandbox unavailable: {e}"
	return None


pytestmark = [pytest.mark.db, pytest.mark.toolchain, pytest.mark.sandbox,
	pytest.mark.skipif(_missing() is not None, reason=str(_missing()))]


@pytest.fixture
def evaluate(db_url, data_dirs, tmp_path, monkeypatch):
	"""Queue a submission and run the evaluator; returns (result, score, log) of the submission."""
	import evaluator
	from store import submissions
	monkeypatch.setattr(evaluator, "TASKS_DIR", str(data_dirs / "tasks"))
	monkeypatch.setattr(evaluator, "JOB_ROOT", str(tmp_path / "jobs"))
	user_id = create_user("student")

	def run(task_file, source):
		task_id = sql_value("SELECT id FROM tasks WHERE path = :p", p=task_file)
		if task_id is None:
			task_id = create_task(sql_value("SELECT coalesce(max(id), 0) + 1 FROM tasks"), task_file)
		submission_id = submissions.submit(user_id, task_id, source)
		assert evaluator.evaluate_pending() == 1
		assert sql_value("SELECT status FROM submissions WHERE id = :id", id=submission_id) == "done"
		assert os.listdir(tmp_path / "jobs") == []	# job directories are removed
		return sql("SELECT result, score, log FROM submissions WHERE id = :id", id=submission_id)[0]

	return run


def data(name):
	with open(os.path.join(DATA, name)) as f:
		return f.read()


def test_correct_solution(evaluate):
	result, score, log = evaluate("addition.toml", data("addition_solution.S"))
	assert result == 0 and score > 0, log


def test_wrong_solution(evaluate):
	result, _, log = evaluate("addition.toml", ".globl _start\n.text\n_start:\n\tli a1, 1\n\tebreak\n")
	assert result == 1 and "FAILED" in log


def test_cycle_limit(evaluate):
	result, score, _ = evaluate("addition.toml", ".globl _start\n.text\n_start:\n\tj _start\n")
	assert result == 2 and score is None


def test_preprocessed_task(evaluate):
	result, _, log = evaluate("bubble.toml", data("bubble_solution.S"))
	assert result == 0, log


def test_uart_check_not_carried_to_next_testcase(evaluate, data_dirs):
	shutil.copy(os.path.join(DATA, "uart_state.toml"), data_dirs / "tasks" / "uart_state.toml")
	result, _, log = evaluate("uart_state.toml", data("uart_echo.S"))
	assert result == 0, log


@pytest.mark.parametrize("target", ["/etc/passwd", "/proc/self/environ", os.path.join(ROOT, "pyproject.toml")])
def test_incbin_cannot_read_host_files(evaluate, target):
	"""The incident: a C submission embedding a host file with .incbin."""
	source = data("incbin_exploit.c").replace("FILE_TO_LEAK", target)
	result, _, log = evaluate("calculator.toml", source)
	assert result != 0
	assert "root:" not in log and "[project]" not in log and "PATH=" not in log
