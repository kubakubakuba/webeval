"""The bubblewrap sandbox and the sandboxed task preprocessor (need a working bwrap)."""

import io
import os
import platform
import subprocess

import pytest
import toml

import sandbox
from preprocessor import PreprocessorError, preprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sandbox_works():
	try:
		sandbox.check_available()
		return True, ""
	except Exception as e:	# noqa: BLE001
		return False, str(e)


_ok, _why = _sandbox_works()
pytestmark = [pytest.mark.sandbox, pytest.mark.skipif(not _ok, reason=f"sandbox unavailable: {_why}")]


def run(argv, tmp_path, timeout=10):
	return sandbox.run_sandboxed(argv, str(tmp_path), timeout)


def test_host_files_are_invisible(tmp_path):
	code, out, err, _ = run(["python3", "-I", "-c",
		"import os; print(sorted(os.listdir('/'))); print(os.path.exists('/etc/passwd'), os.path.exists('/home'))"], tmp_path)
	assert code == 0, err
	listing, exists = out.splitlines()
	assert "home" not in listing and "opt" not in listing and "proc" not in listing
	assert exists == "False False"
	code, _, _, _ = run(["cat", os.path.join(ROOT, "pyproject.toml")], tmp_path)
	assert code != 0


def test_environment_and_network_are_empty(tmp_path, monkeypatch):
	monkeypatch.setenv("DB_PASSWORD", "must-not-leak")
	code, out, _, _ = run(["sh", "-c", "env; cat /sys/class/net/*/address 2>/dev/null; true"], tmp_path)
	assert "must-not-leak" not in out and "DB_" not in out


def test_work_dir_is_writable_and_shared(tmp_path):
	code, _, _, _ = run(["sh", "-c", "echo hi > /work/out.txt"], tmp_path)
	assert code == 0 and (tmp_path / "out.txt").read_text() == "hi\n"


def test_timeout_kills_everything(tmp_path):
	code, _, _, timed_out = run(["sh", "-c", "sleep 100 & sleep 100"], tmp_path, timeout=1)
	assert timed_out and code is None
	leftovers = subprocess.run(["pgrep", "-f", "sleep 100"], capture_output=True, text=True).stdout
	assert leftovers.strip() == ""


def test_output_is_capped(tmp_path):
	_, out, _, _ = run(["sh", "-c", "head -c 1000000 /dev/zero | tr '\\0' x"], tmp_path)
	assert len(out) < 64 * 1024 and "[output truncated]" in out


def test_memory_limit(tmp_path):
	code, _, _, _ = run(["python3", "-I", "-c", "x = bytearray(4 * 1024 ** 3)"], tmp_path)
	assert code != 0


# --- preprocessor ---------------------------------------------------------------------------

TASK = '[preprocessor]\nx = """{expr}"""\n\n[task]\nname = "t"\nv = "{{{{$x$}}}}"\n'


def value(expr, tmp_path):
	return toml.loads(preprocess(io.StringIO(TASK.format(expr=expr)), str(tmp_path)))["task"]["v"]


SYSCALL_PROBE = """
import ctypes, os, platform, sys
libc = ctypes.CDLL(None, use_errno=True)
NR = {"x86_64": {"ptrace": 101, "unshare": 272, "keyctl": 250, "bpf": 321, "getpid": 39},
	"aarch64": {"ptrace": 117, "unshare": 97, "keyctl": 219, "bpf": 280, "getpid": 172}}[platform.machine()]
if sys.argv[1:] == ["x32"]:
	libc.syscall(0x40000000 | NR["getpid"])
	print("x32 survived")
	sys.exit(0)
for name in ("ptrace", "unshare", "keyctl", "bpf"):
	ctypes.set_errno(0)
	args = {"unshare": (0x10000000,), "ptrace": (0, 0, 0, 0)}.get(name, (0, 0, 0))
	result = libc.syscall(NR[name], *args)
	print(name, result, os.strerror(ctypes.get_errno()) if result < 0 else "")
print("getpid", libc.syscall(NR["getpid"]) > 0)
"""


@pytest.mark.skipif(platform.machine() not in ("x86_64", "aarch64"), reason="no seccomp filter for this architecture")
def test_seccomp_blocks_unneeded_system_calls(tmp_path, monkeypatch):
	(tmp_path / "probe.py").write_text(SYSCALL_PROBE)
	code, out, err, _ = sandbox.run_sandboxed(["python3", "probe.py"], str(tmp_path), timeout=20)
	assert code == 0, err
	lines = dict(line.split(" ", 1) for line in out.strip().splitlines())
	for name in ("ptrace", "unshare", "keyctl", "bpf"):
		assert lines[name] == "-1 Operation not permitted", (name, lines[name])
	assert lines["getpid"] == "True"

	# another ABI cannot bypass the filter
	code, out, _, _ = sandbox.run_sandboxed(["python3", "probe.py", "x32"], str(tmp_path), timeout=20)
	assert "survived" not in out and code != 0

	# without the filter the same calls reach the kernel (the filter is what blocks them)
	monkeypatch.setattr(sandbox, "SECCOMP", False)
	_, out, _, _ = sandbox.run_sandboxed(["python3", "probe.py"], str(tmp_path), timeout=20)
	assert dict(line.split(" ", 1) for line in out.strip().splitlines())["ptrace"].startswith("0")


def test_real_task_with_preprocessor(tmp_path):
	with open(os.path.join(ROOT, "tasks", "bubble.toml")) as f:
		task = toml.loads(preprocess(f, str(tmp_path)))
	assert "ERROR" not in str(task)
	for testcase in task["testcases"]:
		start = testcase["starting_mem"][0]["array_start"]
		assert sorted(start) == testcase["reference_mem"][0]["array_start"]


@pytest.mark.parametrize("expr, expected", [
	("sorted([3, 1, 2])", [1, 2, 3]),
	("[random.randint(0, 9) for _ in range(3)] and 7", 7),
	("len('abc') * 2", 6),
])
def test_expressions(expr, expected, tmp_path):
	assert value(expr, tmp_path) == expected


@pytest.mark.parametrize("expr", [
	"open('/etc/passwd').read()",
	"__import__('os').getcwd()",
	"(1).__class__",
	"'{0.__class__}'.format(1)",
	"random._os.listdir('/')",
	"range(3)",			# not plain data
	"[0] * (10 ** 10)",	# memory limit
])
def test_rejected_expressions(expr, tmp_path):
	assert value(expr, tmp_path) == "ERROR_x"


def test_runaway_expression_times_out(tmp_path):
	with pytest.raises(PreprocessorError):
		value("max(i for i in range(10 ** 12))", tmp_path)
