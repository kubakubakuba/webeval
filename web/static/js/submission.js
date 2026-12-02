// submission.html: the source and the evaluation log of one submission
(function () {
	var data = pageData();
	var source = document.getElementById('codeMirror');
	if (source && data.source !== null) {
		CodeMirror(source, {
			value: data.source,
			lineNumbers: true,
			mode: data.language === 'c' ? 'text/x-csrc' : 'gas',
			lineWrapping: true,
			viewportMargin: Infinity,
			readOnly: true,
			theme: data.theme || 'default'
		}).setSize('auto', 'auto');
	}
	var log = document.getElementById('logCodeMirror');
	if (log && data.log) {
		defineLogMode();
		CodeMirror(log, {
			value: data.log,
			lineNumbers: true,
			mode: 'qtrvsimLog',
			lineWrapping: true,
			viewportMargin: Infinity,
			readOnly: true
		}).setSize('auto', 'auto');
	}
})();
