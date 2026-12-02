"""Evaluator logic that needs neither the sandbox nor the simulator."""

import pytest

from preprocessor import PreprocessorError, _check_value
from qtrvsim import QtRVSim


def test_reset_forgets_all_testcase_state(tmp_path):
	"""A testcase must never inherit checks or inputs from the previous one (UART leak)."""
	sim = QtRVSim(submission_file=str(tmp_path / "submission.S"), working_dir=str(tmp_path))
	sim.set_args("--dump-cycles --cycle-limit 100")
	sim.set_reference_ending_uart("expected", "__uart.out")
	sim.set_input_uart("input", "__uart.in")
	sim.set_starting_memory({"input_val": [1, 2]})
	sim.set_reference_ending_memory({"output": [3]})
	sim.set_reference_ending_regs({"a0": 1})
	sim.set_private()
	sim.cycle_limit_exceeded = True
	sim.cache_stats["i-cache:hit"] = 5

	sim.reset()

	fresh = QtRVSim(submission_file=str(tmp_path / "submission.S"), working_dir=str(tmp_path))
	for field in ("do_set_compare_uart", "reference_uart", "uart_file", "input_uart", "uart_arg", "mem_arg",
			"starting_memory_files", "mem_output_files", "do_compare_memory", "do_compare_registers",
			"is_private", "cycle_limit_exceeded", "cache_stats", "compare_registes", "reference_memory"):
		assert getattr(sim, field) == getattr(fresh, field), field

	# the files written for the testcase are gone, task level settings stay
	assert list(tmp_path.iterdir()) == []
	assert sim.cycle_limit == 100 and sim.cycle_limit_set


@pytest.mark.parametrize("value", [1, 2.5, "s", True, [1, [2, "x"]], []])
def test_plain_values_accepted(value):
	_check_value(value)


@pytest.mark.parametrize("value", [{"a": 1}, None, (1, 2), [[[[[[[[[[1]]]]]]]]]]])
def test_other_values_rejected(value):
	with pytest.raises(PreprocessorError):
		_check_value(value)
