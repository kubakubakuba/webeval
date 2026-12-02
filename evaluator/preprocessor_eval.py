"""Evaluates the [preprocessor] expressions of a task. Runs INSIDE the sandbox only.

Standard library only: the sandbox has the system python3 but not the evaluator's packages.
Reads  /work/variables.json  [[name, expression], ...]  (in definition order)
Writes /work/values.json     {name: {"value": ...} | {"error": "..."}}
"""
import ast
import json
import random
import sys

SAFE_BUILTINS = {
	'range': range,
	'sorted': sorted,
	'list': list,
	'int': int,
	'len': len,
	'min': min,
	'max': max,
	'abs': abs,
}

FORBIDDEN_NAMES = {'eval', 'exec', 'compile', 'open', 'getattr', 'setattr', 'delattr', 'globals', 'locals', 'vars', '__import__'}
FORBIDDEN_ATTRS = {'format', 'format_map'} # "{0.__class__}".format(x) reaches attributes without an ast.Attribute

def validate_and_compile(source):
	try:
		tree = ast.parse(source, mode='eval')
	except SyntaxError:
		raise ValueError("Code must be a single valid expression. No semicolons, no statements.")

	for node in ast.walk(tree):
		#block access to __class__, __bases__, etc
		if isinstance(node, ast.Attribute) and (node.attr.startswith('_') or node.attr in FORBIDDEN_ATTRS):
			raise ValueError(f"Access to attribute '{node.attr}' is forbidden.")

		if isinstance(node, ast.Name) and (node.id in FORBIDDEN_NAMES or node.id.startswith('__')):
			raise ValueError(f"Name '{node.id}' is forbidden.")

	return compile(tree, filename="<preprocessor>", mode="eval")

def main(workdir):
	with open(f"{workdir}/variables.json") as f:
		variables = json.load(f)

	safe_globals = {'__builtins__': SAFE_BUILTINS, 'random': random}
	context = {}
	values = {}

	for name, source in variables:
		try:
			value = eval(validate_and_compile(str(source)), safe_globals, context)
			json.dumps(value) # only plain data can leave the sandbox
			context[name] = value
			values[name] = {'value': value}
		except Exception as e:
			values[name] = {'error': f"{type(e).__name__}: {e}"}

	with open(f"{workdir}/values.json", 'w') as f:
		json.dump(values, f)

if __name__ == "__main__":
	main(sys.argv[1] if len(sys.argv) > 1 else "/work")
