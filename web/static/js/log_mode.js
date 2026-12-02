// CodeMirror mode of evaluation logs: times, arguments, PASSED/FAILED, registers, values
function defineLogMode() {
	if (!window.CodeMirror || CodeMirror.modes.qtrvsimLog) return;
	CodeMirror.defineMode('qtrvsimLog', function () {
		return {
			token: function (stream) {
				if (stream.match(/\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/)) return 'time-string';
				if (stream.match(/Arguments:.*$/)) return 'argument';
				if (stream.match(/FAILED/)) return 'failed';
				if (stream.match(/PASSED/)) return 'passed';
				if (stream.match(/(register \w+|memory at 0x[0-9A-Fa-f]+)/)) return 'register-memory';
				if (stream.match(/ \b\d+\b,/)) return 'expected-number-value';
				if (stream.match(/ \b\d+\b$/)) return 'provided-number-value';
				stream.next();
				return null;
			}
		};
	});
	CodeMirror.defineMIME('text/qtrvsimLog', 'qtrvsimLog');
}
