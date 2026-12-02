"""Seccomp filter of the sandbox (bwrap --seccomp): system calls the toolchain and the simulator
never need, which only widen the kernel's attack surface for submitted programs and build scripts.

A classic BPF program, built here without libseccomp:
  - the architecture must be the host's (x86_64 or aarch64); other ABIs (i386 via int 0x80,
    x32) kill the process, so the syscall numbers below cannot be bypassed
  - blocked system calls fail with EPERM, everything else is allowed

The user namespace, capability drop and read-only mounts of bwrap are the main barrier; this
filter is defence in depth (namespace and mount syscalls, kernel keyrings, BPF, perf, io_uring,
ptrace, modules, clock and host settings).
"""

import errno
import platform
import struct

# struct seccomp_data: int nr; __u32 arch; ...
_NR_OFFSET, _ARCH_OFFSET = 0, 4

_LD_W_ABS = 0x20		# BPF_LD | BPF_W | BPF_ABS
_JEQ_K = 0x15			# BPF_JMP | BPF_JEQ | BPF_K
_JGE_K = 0x35			# BPF_JMP | BPF_JGE | BPF_K
_RET_K = 0x06			# BPF_RET | BPF_K

RET_ALLOW = 0x7fff0000
RET_KILL_PROCESS = 0x80000000
RET_ERRNO = 0x00050000

AUDIT_ARCH_X86_64 = 0xC000003E
AUDIT_ARCH_AARCH64 = 0xC00000B7
X32_SYSCALL_BIT = 0x40000000

# numbers from the kernel headers (asm/unistd_64.h, asm-generic/unistd.h)
BLOCKED = {
	"x86_64": (AUDIT_ARCH_X86_64, {
		"ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311, "kcmp": 312,
		"keyctl": 250, "add_key": 248, "request_key": 249, "bpf": 321, "perf_event_open": 298,
		"userfaultfd": 323, "mount": 165, "umount2": 166, "pivot_root": 155, "chroot": 161,
		"unshare": 272, "setns": 308, "move_mount": 429, "open_tree": 428, "fsopen": 430,
		"fsconfig": 431, "fsmount": 432, "fspick": 433, "mount_setattr": 442, "kexec_load": 246,
		"kexec_file_load": 320, "init_module": 175, "finit_module": 313, "delete_module": 176,
		"reboot": 169, "swapon": 167, "swapoff": 168, "acct": 163, "quotactl": 179, "quotactl_fd": 443,
		"syslog": 103, "settimeofday": 164, "clock_settime": 227, "clock_adjtime": 305, "adjtimex": 159,
		"sethostname": 170, "setdomainname": 171, "iopl": 172, "ioperm": 173,
		"open_by_handle_at": 304, "name_to_handle_at": 303, "lookup_dcookie": 212,
		"io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427, "fanotify_init": 300,
		"uselib": 134, "ustat": 136, "sysfs": 139, "_sysctl": 156, "vhangup": 153, "nfsservctl": 180,
	}),
	"aarch64": (AUDIT_ARCH_AARCH64, {
		"ptrace": 117, "process_vm_readv": 270, "process_vm_writev": 271, "kcmp": 272,
		"keyctl": 219, "add_key": 217, "request_key": 218, "bpf": 280, "perf_event_open": 241,
		"userfaultfd": 282, "mount": 40, "umount2": 39, "pivot_root": 41, "chroot": 51,
		"unshare": 97, "setns": 268, "move_mount": 429, "open_tree": 428, "fsopen": 430,
		"fsconfig": 431, "fsmount": 432, "fspick": 433, "mount_setattr": 442, "kexec_load": 104,
		"kexec_file_load": 294, "init_module": 105, "finit_module": 273, "delete_module": 106,
		"reboot": 142, "swapon": 224, "swapoff": 225, "acct": 89, "quotactl": 60, "quotactl_fd": 443,
		"syslog": 116, "settimeofday": 170, "clock_settime": 112, "clock_adjtime": 266, "adjtimex": 171,
		"sethostname": 161, "setdomainname": 162, "open_by_handle_at": 265, "name_to_handle_at": 264,
		"lookup_dcookie": 18, "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
		"fanotify_init": 262, "vhangup": 58, "nfsservctl": 42,
	}),
}


class UnsupportedArchitecture(Exception):
	pass


def _insn(code, k, jt=0, jf=0):
	return struct.pack("=HBBI", code, jt, jf, k)


def build(machine=None) -> bytes:
	"""The filter program for the machine (default: this one), as bwrap --seccomp reads it."""
	machine = machine or platform.machine()
	if machine not in BLOCKED:
		raise UnsupportedArchitecture(f"no seccomp filter for {machine}")
	arch, table = BLOCKED[machine]
	numbers = sorted(set(table.values()))

	program = [
		_insn(_LD_W_ABS, _ARCH_OFFSET),
		_insn(_JEQ_K, arch, jt=1, jf=0),			# the host architecture: continue
		_insn(_RET_K, RET_KILL_PROCESS),
		_insn(_LD_W_ABS, _NR_OFFSET),
	]
	if machine == "x86_64":
		# x32 ABI (same arch value, numbers with bit 30 set)
		program += [_insn(_JGE_K, X32_SYSCALL_BIT, jt=0, jf=1), _insn(_RET_K, RET_KILL_PROCESS)]
	# each blocked number jumps over the remaining comparisons and the allow to the deny
	for i, number in enumerate(numbers):
		remaining = len(numbers) - i - 1
		program.append(_insn(_JEQ_K, number, jt=remaining + 1, jf=0))
	program += [
		_insn(_RET_K, RET_ALLOW),
		_insn(_RET_K, RET_ERRNO | errno.EPERM),
	]
	return b"".join(program)
