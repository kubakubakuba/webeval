import os
import resource
import shutil
import signal
import subprocess
import tempfile

import seccomp_filter

# Every untrusted tool (make, gcc/as/ld, qtrvsim_cli) runs through run_sandboxed().
# The sandbox sees a read-only /usr, an empty /tmp and the job directory mounted at /work.
# Nothing else from the host (project directory, .env, /etc, /opt, /home) is visible,
# there is no network and the environment is cleared.

WORK_DIR = "/work"

BWRAP = shutil.which("bwrap")

# Extra read-only binds for toolchains installed outside /usr, colon separated (e.g. "/opt/riscv")
EXTRA_RO_BINDS = [p for p in os.getenv("SANDBOX_RO_BINDS", "").split(":") if p]
SANDBOX_PATH = os.getenv("SANDBOX_PATH", "/usr/local/bin:/usr/bin:/bin")

MEM_LIMIT = int(os.getenv("SANDBOX_MEM_LIMIT", 1024 * 1024 * 1024))	#bytes of address space per process
FSIZE_LIMIT = int(os.getenv("SANDBOX_FSIZE_LIMIT", 16 * 1024 * 1024))	#bytes per written file
NPROC_LIMIT = int(os.getenv("SANDBOX_NPROC_LIMIT", 0))					#0 = rely on cgroup limits (TasksMax / pids_limit)
OUTPUT_CAP = int(os.getenv("SANDBOX_OUTPUT_CAP", 16 * 1024))			#bytes of stdout/stderr returned to the caller
# The toolchain and qtrvsim_cli work without /proc. Mounting a fresh procfs is also refused by the kernel
# under Docker and systemd's ProtectKernelTunables=, which over-mount parts of the existing /proc.
MOUNT_PROC = os.getenv("SANDBOX_MOUNT_PROC", "0") == "1"
# seccomp filter of system calls the tools never need (seccomp_filter.py); "0" turns it off, e.g. on an
# architecture without a filter
SECCOMP = os.getenv("SANDBOX_SECCOMP", "1") != "0"

class SandboxError(Exception):
	pass

def _root_args():
	'''Bind the system directories needed to run the toolchain, read-only.'''
	args = ["--ro-bind", "/usr", "/usr"]

	#replicate merged-/usr symlinks (/bin -> usr/bin, ...) or bind real directories
	for path in ("/bin", "/sbin", "/lib", "/lib32", "/lib64"):
		if os.path.islink(path):
			args += ["--symlink", os.readlink(path), path]
		elif os.path.isdir(path):
			args += ["--ro-bind", path, path]

	if os.path.exists("/etc/ld.so.cache"):
		args += ["--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"]

	for path in EXTRA_RO_BINDS:
		args += ["--ro-bind", path, path]

	return args

_seccomp_program = None

def _seccomp_program_bytes():
	global _seccomp_program
	if _seccomp_program is None:
		try:
			_seccomp_program = seccomp_filter.build()
		except seccomp_filter.UnsupportedArchitecture as e:
			raise SandboxError(f"{e}; set SANDBOX_SECCOMP=0 to run the sandbox without it")
	return _seccomp_program

def _bwrap_args(workdir, seccomp_fd=None):
	return [
		BWRAP,
		*(["--seccomp", str(seccomp_fd)] if seccomp_fd is not None else []),
		"--unshare-all",		#user, ipc, pid, net, uts, cgroup namespaces
		"--die-with-parent",
		"--new-session",
		"--cap-drop", "ALL",
		"--clearenv",
		"--setenv", "PATH", SANDBOX_PATH,
		"--setenv", "HOME", WORK_DIR,
		"--setenv", "LANG", "C.UTF-8",
		*_root_args(),
		*(["--proc", "/proc"] if MOUNT_PROC else []),
		"--dev", "/dev",
		"--tmpfs", "/tmp",
		"--bind", workdir, WORK_DIR,
		"--chdir", WORK_DIR,
		"--",
	]

def _set_limits(cpu_seconds):
	def apply():
		resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
		resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
		resource.setrlimit(resource.RLIMIT_FSIZE, (FSIZE_LIMIT, FSIZE_LIMIT))
		resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
		if NPROC_LIMIT > 0:
			resource.setrlimit(resource.RLIMIT_NPROC, (NPROC_LIMIT, NPROC_LIMIT))
	return apply

def _read_capped(f, cap):
	'''Read at most cap bytes; when longer keep the head and the tail (simulator statistics are printed last).'''
	size = f.seek(0, os.SEEK_END)
	f.seek(0)
	if size <= cap:
		return f.read().decode("utf-8", errors="replace")

	head = f.read(cap // 2)
	f.seek(size - cap // 2)
	tail = f.read()
	return head.decode("utf-8", errors="replace") + "\n[output truncated]\n" + tail.decode("utf-8", errors="replace")

def run_sandboxed(argv, workdir, timeout, output_cap=OUTPUT_CAP):
	'''Run argv inside the sandbox with workdir mounted as /work (also the cwd).

	Returns:
		(returncode, stdout, stderr, timed_out); returncode is None on timeout.'''
	if BWRAP is None:
		raise SandboxError("bubblewrap (bwrap) is not installed")

	with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as program:
		seccomp_fd = None
		if SECCOMP:
			#bwrap reads the filter from an inherited file descriptor
			program.write(_seccomp_program_bytes())
			program.flush()
			program.seek(0)
			seccomp_fd = program.fileno()
		process = subprocess.Popen(
			_bwrap_args(os.path.abspath(workdir), seccomp_fd) + list(argv),
			stdin=subprocess.DEVNULL,
			stdout=out,
			stderr=err,
			start_new_session=True,
			preexec_fn=_set_limits(int(timeout) + 1),
			pass_fds=(seccomp_fd,) if seccomp_fd is not None else (),
		)

		timed_out = False
		try:
			process.wait(timeout=timeout)
		except subprocess.TimeoutExpired:
			timed_out = True
			#bwrap is the group leader; killing it tears down the whole pid namespace
			try:
				os.killpg(process.pid, signal.SIGKILL)
			except ProcessLookupError:
				pass
			process.wait()

		return (
			None if timed_out else process.returncode,
			_read_capped(out, output_cap),
			_read_capped(err, output_cap),
			timed_out,
		)

def check_available():
	'''Fail closed: make sure the sandbox actually works before evaluating anything.'''
	with tempfile.TemporaryDirectory() as d:
		try:
			returncode, _, stderr, _ = run_sandboxed(["sh", "-c", "test ! -e /etc/passwd && test -w /work"], d, timeout=10)
		except (OSError, SandboxError) as e:
			raise SandboxError(f"sandbox probe failed: {e}")

		if returncode != 0:
			raise SandboxError(f"sandbox probe failed (exit {returncode}): {stderr.strip()}")
