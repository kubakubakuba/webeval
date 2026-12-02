import json
import os
import re
import shutil
import sys
import tempfile
import toml
from sandbox import run_sandboxed

RE = r'\"\{\{\$\s*(\w+)\s*\$\}\}\"'

EVAL_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "preprocessor_eval.py")
SANDBOX_PYTHON = os.getenv("SANDBOX_PYTHON", "python3") # resolved inside the sandbox (SANDBOX_PATH)
TIMEOUT = 10 #seconds for evaluating all expressions of a task
MAX_VALUES_BYTES = 4 * 1024 * 1024
MAX_DEPTH = 8

class PreprocessorError(Exception):
	pass

def _check_value(value, depth=0):
	'''Only plain TOML-compatible data may come back from the sandbox.'''
	if depth > MAX_DEPTH:
		raise PreprocessorError("value nested too deeply")
	if isinstance(value, list):
		for item in value:
			_check_value(item, depth + 1)
	elif not isinstance(value, (bool, int, float, str)):
		raise PreprocessorError(f"unsupported value type {type(value).__name__}")

def evaluate_variables(variables, workdir):
	'''Evaluate the [preprocessor] expressions (admin-authored Python) inside the sandbox.

	Args:
		variables (dict): {name: expression}, in definition order.
		workdir (str): an empty private directory, mounted as /work in the sandbox.

	Returns:
		dict {name: value}; a variable whose expression failed gets "ERROR_<name>".'''
	shutil.copy(EVAL_SCRIPT, os.path.join(workdir, "preprocessor_eval.py"))
	with open(os.path.join(workdir, "variables.json"), 'w') as f:
		json.dump([[name, str(code)] for name, code in variables.items()], f)

	# -I: isolated mode, nothing from the environment or the working directory is imported
	returncode, _, stderr, timed_out = run_sandboxed(
		[SANDBOX_PYTHON, "-I", "preprocessor_eval.py", "/work"], workdir, TIMEOUT)

	if timed_out:
		raise PreprocessorError(f"preprocessor timed out after {TIMEOUT} seconds")
	if returncode != 0:
		raise PreprocessorError(f"preprocessor failed (exit {returncode}): {stderr.strip()}")

	values_file = os.path.join(workdir, "values.json")
	if os.path.getsize(values_file) > MAX_VALUES_BYTES:
		raise PreprocessorError("preprocessor output too large")

	with open(values_file) as f:
		results = json.load(f)

	context = {}
	for name in variables:
		result = results.get(name) if isinstance(results, dict) else None
		if isinstance(result, dict) and 'value' in result:
			_check_value(result['value'])
			context[name] = result['value']
		else:
			error = result.get('error') if isinstance(result, dict) else "no result"
			print(f"Preprocessor error in variable '{name}': {error}")
			context[name] = f"ERROR_{name}"

	return context

def preprocess(f, workdir):
	'''Expand the {{$ name $}} placeholders of a task file.

	Args:
		f: the open task file.
		workdir (str): an empty private directory for the sandboxed evaluation (only used when
			the task has a [preprocessor] section).'''
	toml_content = f.read()
	toml_dict = toml.loads(toml_content)

	if 'preprocessor' in toml_dict:
		context = evaluate_variables(toml_dict.pop('preprocessor'), workdir)
	else:
		context = {}

	def replace_placeholder(match):
		var_name = match.group(1)
		if var_name in context:
			value = context[var_name]
			#dump the new toml string v=res
			return toml.dumps({'v': value}).strip().split('= ', 1)[1]
		else:
			print(f"Undefined variable '{var_name}' in placeholder")
			return f'"UNDEFINED_{var_name}"'

	toml_content_no_preprocessor = re.sub(r'\[preprocessor\][\s\S]*?(?=\n\[|$)', '', toml_content, count=1)
	processed_toml_content = re.sub(RE, replace_placeholder, toml_content_no_preprocessor)

	return processed_toml_content

if __name__ == "__main__":
	if len(sys.argv) != 2:
		print("Usage: python preprocessor.py input_file.toml")
		sys.exit(1)

	with open(sys.argv[1], 'r') as f, tempfile.TemporaryDirectory() as d:
		print(preprocess(f, d))
