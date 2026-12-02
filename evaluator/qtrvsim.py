from datetime import datetime
import re
from collections import defaultdict
import os
import json
from sandbox import run_sandboxed

MAX_UART_READ = 64 * 1024 #bytes of UART output read back into the log
JSON_OUTPUT_FILE = "qtrvsim_output.json"

class QtRVSim:
	def __init__(self, submission_file="", working_dir=""):
		'''Create the QtRvSim evaluator object.

		Args:
			args (str): The arguments to pass to qtrvsim.
			submission_file (str): The submission file to evaluate.
			working_dir (str): The working directory to store the files.
		'''

		self.log = f"Evaluation started on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
		#self.log += f"Submission file: {submission_file}\n\n"
		self.log += f"Error log:"

		self.working_dir = working_dir

		self.args = ""
		self.custom_files = []
		self.submission_file = submission_file

		self.scoring_expr = [] # Score is the sum of these fields

		self.timeout_time = 10 	#seconds
		self.cycle_limit = 0 	#cycles
		self.cycle_limit_set = False

		self.verbose = False

		self.mem_output_files_prefix = working_dir + "/"
		self.starting_memory_files_prefix = working_dir + "/"

		self.register_names = [
			"zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2",
			"s0", "s1", "a0", "a1", "a2", "a3", "a4", "a5",
			"a6", "a7", "s2", "s3", "s4", "s5", "s6", "s7",
			"s8", "s9", "s10","s11", "t3", "t4", "t5", "t6"
		]

		self.results = {} # testcase name -> (result, cycles score, cache score), kept for the whole task

		self.makefile_present = False
		self.makefile_successfull = True
		self.makefile_log = ""

		self._init_testcase_state()

	def _init_testcase_state(self):
		'''Set everything that describes or results from a single testcase to its initial value.

		Called from __init__ and reset(), so a testcase never sees the checks, inputs or outputs
		of the previous one (e.g. a UART comparison carried over to a testcase without UART).'''
		self.mem_arg = ""
		self.dump_mem_arg = ""
		self.uart_arg = ""
		self.uart_file = ""
		self.input_uart = ""

		self.compare_registes = defaultdict(int) # registers to compare
		self.reference_memory = defaultdict(list) # memory to compare
		self.reference_uart = ""
		self.starting_memory_addresses = []

		self.mem_output_files = []
		self.starting_memory_files = []

		self.do_compare_registers = False
		self.do_compare_memory = False
		self.do_set_starting_memory = False
		self.do_set_compare_uart = False
		self.do_set_input_uart = False

		self.is_private = False

		self.cycles = -1
		self.result = -1
		self.cycle_limit_exceeded = False
		self.cache_stats = defaultdict(int)
		self.scores = defaultdict(int)

		self.regs = defaultdict(int)
		self.mem = defaultdict(list)
		self.uart = ""

		self.error_log = ""

	def get_result(self) -> int:
		'''Return the result of the evaluation.'''
		return self.result
	
	def get_cycles(self) -> int:
		'''Return the cycles of the evaluation.'''
		return self.cycles
	
	def get_scores(self) -> dict:
		'''Return the scores of the evaluation.'''
		return self.scores
	
	def get_log(self) -> str:
		'''Return the log of the evaluation.'''
		return self.log
	
	def set_args(self, args):
		'''Set the arguments to pass to qtrvsim.
		
		Args:
			args (str): The arguments to pass to qtrvsim.
		'''
		self.args = args

		#find --cycle-limit <int:value>
		match = re.search(r"--cycle-limit (\d+)", args)
		if match:
			self.cycle_limit = int(match.group(1))
			self.cycle_limit_set = True

	def set_submission_file(self, submission_file):
		'''Set the submission file to evaluate.
		
		Args:
			submission_file (str): The submission file to evaluate.
		'''
		self.submission_file = submission_file

	def set_do_compare_registers(self, val=True):
		'''Set whether to compare registers or not.'''
		self.do_compare_registers = val

	def set_do_compare_memory(self, val=True):
		'''Set whether to compare memory or not.'''
		self.do_compare_memory = val
		if not val:
			self.mem_arg = ""
			self.dump_mem_arg = ""

	def set_do_compare_uart(self, val=True):
		'''Set whether to compare uart or not.'''
		self.do_set_compare_uart = val

	def set_reference_ending_regs(self, reg_dict):
		'''Pass a dict of values to compare against.
		
		Args:
			reg_dict (dict): A dictionary of the form {register_name: value}.'''
		self.set_do_compare_registers(True) #compare registers
		self.compare_registes = reg_dict

	def set_reference_ending_uart(self, uart, uart_file):
		'''Set the reference uart output.
		
		Args:
			uart (str): The reference uart output.
			uart_file (str): The file to save the uart output to.'''
		self.set_do_compare_uart(True) #compare uart
		self.reference_uart = uart
		self.uart_file = f"{self.working_dir}/{uart_file}"
		self.uart_arg += f" --serout {uart_file}"

	def set_starting_memory(self, mem):
		'''Set the starting memory. Pass an array of pairs (address, value).
		
		Args:
			mem (dict): A dictionary of the form {address: [values]}.'''

		for address in mem.keys():
			self.starting_memory_addresses.append(address)
			curr_starting_memory_file = f"{self.starting_memory_files_prefix}{address}.in"
			self.starting_memory_files.append(curr_starting_memory_file)

			with open(curr_starting_memory_file, 'w') as file:
				for val in mem[address]:
					file.write(f"{val}\n")

			self.mem_arg += f" --load-range {address},{address}.in"

	def set_reference_ending_memory(self, mem):
		'''Pass an array of pairs (address, value) to compare against.
		
		Args:
			mem (dict): A dictionary of the form {address: [values]}.'''
		self.set_do_compare_memory(True) #compare memory

		for address in mem.keys():
			curr_mem_output_file = f"{self.mem_output_files_prefix}{address}.out"

			self.mem_output_files.append(curr_mem_output_file)
			memory_len = len(mem[address])

			self.mem_arg += f" --dump-range {address},{memory_len*4},{address}.out"
			for val in mem[address]:
				self.reference_memory[address].append(val)

	def rgx_get_cycles(self, log):
		'''Get the number of cycles from the stdout of qtrvsim_cli.'''
		match = re.search(r"^cycles: (\d+)$", log, re.MULTILINE)
		if match is not None:
			self.cycles = int(match.group(1))
		else:
			self.cycles = -1

	def read_mem_output_file(self):
		'''Read the memory file and set the self.mem dictionary.'''
		self.mem = defaultdict(list) #clear the memory

		for address in self.reference_memory.keys():
			curr_mem_output_file = f"{self.mem_output_files_prefix}{address}.out"
			if not os.path.exists(curr_mem_output_file):
				continue
			with open(curr_mem_output_file, 'r') as file:
				for line in file:
					mem_val = line.strip()
					self.mem[address].append(int(mem_val, 16))

	def read_uart_file(self):
		'''Read the uart file and set the self.uart dictionary.'''
		self.uart = ""
		uart_output_file = f"{self.mem_output_files_prefix}__uart.out"
		if not os.path.exists(uart_output_file):
			return
		with open(uart_output_file, 'r', errors='replace') as file:
			self.uart = file.read(MAX_UART_READ)

	def set_input_uart(self, uart, uart_file):
		'''Save the uart file.
		
		Args:
			uart (str): The uart input.
			uart_file (str): The file to save the uart input to.'''
		self.input_uart = f"{self.working_dir}/{uart_file}"
		with open(f"{self.input_uart}", 'w') as file:
			file.write(uart)
		self.uart_arg += f" --serin {uart_file}"

	def string_diff_and_hex(self, original: str, comparison: str):
		'''Compare two strings and return the differences in hex.'''
		bytes1 = bytes(original, 'utf-8')
		bytes2 = bytes(comparison, 'utf-8')
		log = []

		for i in range(max(len(bytes1), len(bytes2))):
			byte1 = bytes1[i] if i < len(bytes1) else None
			byte2 = bytes2[i] if i < len(bytes2) else None

			if byte1 != byte2:
				byte1_hex = f'{byte1:02x}' if byte1 is not None else 'None'
				byte2_hex = f'{byte2:02x}' if byte2 is not None else 'None'
				log.append(f"position {i}: expected {byte1_hex}, got {byte2_hex}")

		return '\n'.join(log)

	def clear_files(self):
		'''Remove the files of the current testcase and the task files.'''
		for file in self._testcase_files() + self.custom_files:
			try:
				os.remove(file)
			except OSError:
				pass

	def end_eval(self, testcase):
		'''End the evaluation and log the results.
		
		Args:
			testcase (str): The name of the testcase.'''
		self.log += f"\n\nEvaluation ended on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
		
		if self.results.get(testcase) is not None:
			score = self.results[testcase][1] if self.results[testcase][0] == 0 else -1
		else:
			score = 0

		self.log += f"Result: {score}\n"
		self.clear_files()

	def set_private(self):
		'''Set the current evaluation to private.'''
		self.is_private = True

	def create_file(self, file_name, content):
		'''Create a file in the working directory.
		
		Args:
			file_name (str): The name of the file.
			content (str): The content of the file.'''
		with open(f"{self.working_dir}/{file_name}", 'w') as file:
			file.write(content)

		self.custom_files.append(f"{self.working_dir}/{file_name}")

	def _testcase_files(self):
		'''Files created for or by the current testcase.'''
		return self.mem_output_files + self.starting_memory_files + [self.uart_file, self.input_uart, f"{self.working_dir}/{JSON_OUTPUT_FILE}"]

	def reset(self):
		'''Prepare for the next testcase: remove its files and forget all per-testcase state.'''
		for file in self._testcase_files():
			if file and os.path.exists(file):
				os.remove(file)
		self._init_testcase_state()

	def rgx_get_cache_stats(self, log):
		'''Get the cache stats from the stdout of qtrvsim. Set them to the self.cache_stats dictionary.'''

		patterns = {
			r"^i-cache:reads: (\d+)$": ("i-cache:reads", int),
			r"^i-cache:hit: (\d+)$": ("i-cache:hit", int),
			r"^i-cache:miss: (\d+)$": ("i-cache:miss", int),
			r"^i-cache:hit-rate: (\d+\.\d+)$": ("i-cache:hit-rate", float),
			r"^i-cache:stalled-cycles: (\d+)$": ("i-cache:stalled-cycles", int),
			r"^i-cache:improved-speed: (\d+\.\d+)$": ("i-cache:improved-speed", float),
			r"^d-cache:reads: (\d+)$": ("d-cache:reads", int),
			r"^d-cache:hit: (\d+)$": ("d-cache:hit", int),
			r"^d-cache:miss: (\d+)$": ("d-cache:miss", int),
			r"^d-cache:hit-rate: (\d+\.\d+)$": ("d-cache:hit-rate", float),
			r"^d-cache:stalled-cycles: (\d+)$": ("d-cache:stalled-cycles", int),
			r"^d-cache:improved-speed: (\d+\.\d+)$": ("d-cache:improved-speed", float),
		}

		for pattern, (stat_key, value_type) in patterns.items():
			match = re.search(pattern, log, re.MULTILINE)
			if match:
				self.cache_stats[stat_key] = value_type(match.group(1))
		
	def parse_json_output(self, json_file):
		'''Parse the JSON output from qtrvsim and extract registers and cycles.'''
		self.regs = defaultdict(int) #clear the registers
		
		try:
			with open(json_file, 'r') as f:
				data = json.load(f)
			
			if 'cycles' in data and 'cycles' in data['cycles']:
				self.cycles = int(data['cycles']['cycles'])
			else:
				self.cycles = -1
			
			if 'regs' in data:
				regs_data = data['regs']
				
				#store PC
				if 'PC' in regs_data:
					self.regs['PC'] = int(regs_data['PC'], 16)
				
				#store R0-R31 with register names
				for i in range(32):
					reg_key = f'R{i}'
					if reg_key in regs_data:
						self.regs[self.register_names[i]] = int(regs_data[reg_key], 16)
				
				csr_regs = ['mvendorid', 'marchid', 'mimpid', 'mhardid', 'mstatus', 'misa', 'mie', 'mtvec', 'mscratch', 'mepc', 'mcause', 'mtval', 'mip', 'mcycle', 'minstret', 'mtinst', 'mtval2']
				for csr in csr_regs:
					if csr in regs_data:
						self.regs[csr] = int(regs_data[csr], 16)
				
		except FileNotFoundError:
			self.cycles = -1
			if self.verbose:
				print(f"JSON output file not found: {json_file}")
		except json.JSONDecodeError as e:
			self.cycles = -1
			if self.verbose:
				print(f"Error parsing JSON: {e}")

	def rgx_get_registers(self, log):
		'''Get the registers from the stdout of qtrvsim. Set them to the self.regs dictionary.
		DEPRECATED: Use parse_json_output instead.'''
		self.regs = defaultdict(int) #clear the registers

		# Patterns for registers
		patterns = {
			r"PC:(0x[0-9a-fA-F]+)": "PC",
			**{rf"R{i}:(0x[0-9a-fA-F]+)": f"R{i}" for i in range(32)},
			r"mvendorid: (0x[0-9a-fA-F]+)": "mvendorid",
			r"marchid: (0x[0-9a-fA-F]+)": "marchid",
			r"mimpid: (0x[0-9a-fA-F]+)": "mimpid",
			r"mhardid: (0x[0-9a-fA-F]+)": "mhardid",
			r"mstatus: (0x[0-9a-fA-F]+)": "mstatus",
		}

		for pattern, reg_key in patterns.items():
			match = re.search(pattern, log, re.MULTILINE)
			if match:
				self.regs[reg_key] = int(match.group(1), 16)
		
		for i in range(32):
			if f"R{i}" in self.regs:
				self.regs[self.register_names[i]] = self.regs.pop(f"R{i}") #replace Ri values with the register names

	def set_scoring_expr(self, expr):
		for slice in str(expr).split("+"):
			self.scoring_expr.append(slice.strip())

	def compute_score(self):
		self.scores["cycles"] = 0

		if len(self.scoring_expr) == 0:
			self.scores["cycles"] = self.cycles # the default scoring metric is only cycles
			return

		for field in self.scoring_expr: # custom scoring metric
			if field == "cycles":
				self.scores["cycles"] += self.cycles
			elif field in self.cache_stats:
				self.scores["cycles"] += self.cache_stats[field]

	def set_verbose(self, val=True):
		'''Set whether to print the stdout and stderr of qtrvsim to the console.'''
		self.verbose = val

	def log_test_name(self, test_name):
		'''Adds the name of the test to the log.
		
		Args:
			test_name (str): The name of the test.'''
		
		self.log += f"\nRunning: '{test_name}'\n"

	def log_test_result(self, test_name):
		'''Adds the result of the test to the log.
		
		Args:
			test_name (str): The name of the test.'''
		failed = self.result != 0

		if failed:
			self.log += f"\n{test_name} - FAILED\n"
		else:
			self.log += f"\n{test_name} - PASSED\n"

	def create_makefile(self, makefile):
		'''Create a makefile in the working directory.
		
		Args:
			makefile (str): The makefile to create.'''
		self.makefile_present = True
		with open(self.mem_output_files_prefix + "Makefile", 'w') as f:
			f.write(makefile)

	def run_make(self):
		'''Run make in the working directory.'''
		command = ["make"]
		returncode, stdout, stderr, timed_out = run_sandboxed(command, self.working_dir, self.timeout_time)

		if timed_out:
			self.log += f"\nKilled after {self.timeout_time} seconds, while running make."
			self.makefile_successfull = False
		elif returncode == 0:
			self.makefile_successfull = True
		else:
			self.log += "\nMake command failed with return code: {}".format(returncode)
			self.makefile_successfull = False

		self.makefile_log = stderr

		#print(stdout.decode('utf-8') if stdout else '')
		#print(stderr.decode('utf-8') if stderr else '')

	def run_make_clean(self):
		'''Run make clean in the working directory.'''
		command = ["make", "clean"]
		_, stdout, stderr, _ = run_sandboxed(command, self.working_dir, self.timeout_time)
		if self.verbose:
			print(stdout)
			print(stderr)

	def run(self, test_name):
		'''Run qtrvsim with the current configuration.
		
		Args:
			test_name (str): The name of the test.'''
		
		#run qtrvsim with the given arguments, dump the output into the log string
		arguments = self.args + self.mem_arg + self.dump_mem_arg + self.uart_arg
		#print(self.args)
		#print(self.mem_arg)
		#print(self.dump_mem_arg)
		arguments = arguments.split()
		
		json_output_file = f"{self.working_dir}/{JSON_OUTPUT_FILE}"
		submission_name = os.path.basename(self.submission_file)
		command = ["qtrvsim_cli"] + arguments + ["--dump-to-json", JSON_OUTPUT_FILE, "--asm", submission_name]
		
		if self.makefile_present:
			command = ["qtrvsim_cli"] + arguments + ["--dump-to-json", JSON_OUTPUT_FILE, os.path.splitext(submission_name)[0]]

		#outputs must be produced by this run, never left over from a previous one
		for output_file in [json_output_file, self.uart_file] + self.mem_output_files:
			if output_file and os.path.exists(output_file):
				os.remove(output_file)

		if self.verbose:
			print("Running command: ", ' '.join(command), "\n\n\n")
		
		killed = False
		assembly_error = False

		return_code, stdout, stderr, killed = run_sandboxed(command, self.working_dir, self.timeout_time)

		if killed:
			self.log += f"\nKilled after {self.timeout_time} seconds."
		elif return_code != 0 or "error" in stderr or "error" in stdout:
			self.error_log = stdout + stderr
			self.result = 5 #set error flag as a response to the error thrown by qtrvsim_cli
			assembly_error = True

		stdout_text =  "" if killed else stdout
		stderr_text = f'Killed after {self.timeout_time} seconds.' if killed else stderr

		if self.verbose:
			print(f"stdout: {stdout_text}")
			print(stderr_text)
			print(f"error: {self.error_log}")

		was_accepted = 0 #TODO: check if the output is correct

		if not killed:
			self.parse_json_output(json_output_file)
			self.rgx_get_cache_stats(stdout_text)

			if self.do_compare_registers:
				#compare registers
				for reg, value in self.compare_registes.items():
					if self.regs[reg] != value:
						was_accepted = 1

						if not self.is_private:
							self.log += f"\nregister {reg} does not match, \nexpected: {value},\ngot: {self.regs[reg]}\n"

			if self.do_compare_memory:
				self.read_mem_output_file()
				for addr, value in self.reference_memory.items():
					if self.mem[addr] != value:
						was_accepted = 1

						if not self.is_private:
							self.log += f"\nmemory at {addr} does not match, \nexpected: {value},\ngot: {self.mem[addr]}\n"

			if self.do_set_compare_uart:
				self.read_uart_file()
				differece = self.string_diff_and_hex(self.reference_uart, self.uart)

				if differece != '':
					was_accepted = 1

					if not self.is_private:
						self.log += f"\nUART does not match, \nexpected:\n{self.reference_uart}\ngot:\n{self.uart}\n"
						self.log += f"\nDifference:\n{differece}\n"

		if self.cycles >= self.cycle_limit and self.cycle_limit_set:
			self.cycle_limit_exceeded = True
			self.log += f"\nCycle limit exceeded, maximum is: {self.cycle_limit}\n"

		if killed:
			self.result = 2
		elif self.cycle_limit_exceeded:
			self.result = 2
		elif assembly_error:
			self.result = 5
		else:
			self.result = was_accepted

		#save score metrics, -> cycles and cache stats
		self.compute_score() # scoring metric can be provided by task_data
		self.scores["cache"] = self.cache_stats["i-cache:improved-speed"] #scoring metric for cache

		self.results[test_name] = (self.result, self.scores["cycles"], self.scores["cache"])

		self.mem_arg = ""
		self.dump_mem_arg = ""
		self.uart_arg = ""

		if self.verbose:
			print(f"log: {self.get_log()}")
