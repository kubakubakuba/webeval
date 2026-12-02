---
outline: deep
---

# Evaluator module overview

## Requirements

- `qtrvsim_cli` executable is needed to be installed and be present in the system PATH.
- `Python 3.11`
	- `psycopg` (3) module
	- `markdown` module
	- `toml` module

For compilation of assembly files into RISC-V elf files, the `riscv64-unknown-elf-gcc` compiler is needed.

## Introduction

The main evaluation is handled by a python wrapper for QtRVSim called [`evaluator/qtrvsim.py`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/evaluator/qtrvsim.py?ref_type=heads). This module (and the class `QtRVSim`) is constructed in the [`evaluator/evaluator.py`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/blob/main/evaluator/evaluator.py?ref_type=heads) file. The module is responsible for the evaluation of the user's solution and the generation of the evaluation report (that is then saved in the postgres database).

## The evaluation process

The evaluation process is as follows:

1. Claim a submission

The evaluator claims the oldest queued submission (`webeval_common.queue.claim_next`). The claim is
a lease: if the evaluator dies, the submission is claimed again once the lease expires, so several
evaluators can run at the same time and none of them takes a submission another one is working on.

2. Evaluation

The submission is evaluated according to the task definition file (as described in the
[Task creation](./tasks) section).

3. Database update

The result, score and log are stored on the submission, and the user's last and best submission
are updated, in one transaction (`webeval_common.queue.finalize`). See [Database](./database).

New submissions wake the evaluator up immediately (PostgreSQL `LISTEN/NOTIFY`).

:::info
Every submission is evaluated in its own new directory under `JOB_ROOT` (default `/tmp/qtrvsim_web_eval/`),
mounted as `/work` in the bubblewrap sandbox and removed afterwards.
:::

### Sandbox

`make`, the compilers and `qtrvsim_cli` run in bubblewrap (`evaluator/sandbox.py`): new user, PID,
network and IPC namespaces, no capabilities, read-only `/usr`, an empty environment, resource
limits, and only the job directory writable. A seccomp filter (`evaluator/seccomp_filter.py`)
additionally refuses system calls the tools never need: namespaces and mounts, `ptrace`, kernel
keyrings, BPF, perf events, `io_uring`, kernel modules, clock and host settings. Calls through
another ABI (32-bit `int 0x80`, x32) end the process. The filter exists for x86_64 and aarch64;
on other machines the evaluator refuses to start unless `SANDBOX_SECCOMP=0` is set.

Stored evaluation logs are limited to `EVAL_MAX_LOG_CHARS` (256 Ki characters); a longer log keeps
its beginning and its end.

## Evaluator results

| Code | Name | Description |
|------|------|-------------|
| -1   | Pending | The submission is queued or being evaluated. |
| 0    | Accepted | The solution is correct. |
| 1    | Rejected | A testcase produced a wrong result. |
| 2    | Timeout | The solution has exceeded the time or cycle limit. |
| 3    | Cache error | The `#pragma cache:` line is missing or invalid. |
| 4    | Make error | The solution has failed to compile. |
| 5    | Assembly error | The solution has failed to assemble. |
| 99   | Internal evaluator error | The evaluator has encountered an internal error. |

The codes are defined in `webeval_common.queue.ResultCode`.

## Evaluation with Python

The module can be used without the automatic loading of the task file.

This can be done in the following manner (you manually use the `QtRVSim` class methods, the `evaluator` class automatically does that for you):

```python
from qtrvsim import QtRVSim

sim = QtRVSim(args="--d-regs --dump-cycles --cycle-limit 1000", submission_file="file.S")

ending_regs = {
	"a1": 2,
	"a2": 4,
	"a3": 6,
}

starting_mem = {
	"array_start": [2, 4],
}

ending_mem = {
	"array_start": [2, 4, 6],
}

sim.set_reference_ending_regs(ending_regs)
sim.set_starting_memory(starting_mem)
sim.set_reference_ending_memory(ending_mem)
#sim.set_private() #optional, if set to true, does not show errors

sim.run("Testcase 1")

print(sim.get_log())
print(sim.get_scores()["cycles"] if sim.get_result() == 0 else "-1")

sim.reset() 
```

## Local evaluation

You can use a local evaluator, located in [`evaluator/local/`](https://gitlab.fel.cvut.cz/b35apo/qtrvsim-eval-web/-/tree/main/evaluator/local?ref_type=heads). The evaluation process is then performed by writing a simple Python script.

```python
from eval import QtRVSimEvaluator

code = "test.S" 					#your code file
task_file = "test.toml" 			#the task.toml file with the necessary testcases
folder = "/tmp/qtrvsim_web_eval" 	#folder where the evaluation is performed in, usually /tmp/qtrvsim_web_eval

verbose = False						#set this to true if you need more info to debug
log_file = code.replace(".S", ".log") if code.endswith(".S") else code.replace(".c", ".log")

#we create an evaluator object, which uses the QtRVSim class
QEval = QtRVSimEvaluator(folder, verbose)

#we start the evaluation on the task file and the file with the code that is to be evaluated
QEval.evaluate(task_file, code)

#we save the evaluation log to a file
QEval.save_log(log_file)
```