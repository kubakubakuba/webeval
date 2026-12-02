// task.html: status polling of a pending submission, the evaluation log viewer, the administrators' table
(function () {
	var data = pageData();

	// Poll for the evaluation status without reloading the page, reload when it is done
	function showStatus(status) {
		var element = document.getElementById('live-status');
		if (!element || !status.has_submission) return;
		if (status.status === 'running') {
			element.textContent = 'Evaluating now\u2026';
		} else if (status.queue_position === 0) {
			element.textContent = 'Queued, next in line';
		} else if (status.queue_position > 0) {
			element.textContent = 'Queued, ' + status.queue_position + ' ' +
				(status.queue_position === 1 ? 'submission' : 'submissions') + ' ahead';
		}
	}

	if (data.pending) {
		var pollInterval = null;
		var checkEvaluationStatus = function () {
			fetch('/task_status/' + data.task_id)
				.then(function (response) { return response.json(); })
				.then(function (status) {
					if (status.has_submission && status.is_evaluated) {
						clearInterval(pollInterval);
						window.location.reload();
						return;
					}
					showStatus(status);
				})
				.catch(function (error) { console.error('Error checking status:', error); });
		};
		pollInterval = setInterval(checkEvaluationStatus, 3000);
		checkEvaluationStatus();
	}

	// Evaluation log with highlighted results
	var logElement = document.getElementById('resultFileCodeMirror');
	if (data.log && logElement && window.CodeMirror) {
		defineLogMode();

		var logEditor = CodeMirror(logElement, {
			lineNumbers: true,
			mode: 'qtrvsimLog',
			lineWrapping: true,
			viewportMargin: Infinity,
			readOnly: true
		});
		logEditor.setSize('auto', 'auto');
		logEditor.setValue(data.log);
	}
})();

// Administrators: the table of all submissions of the task
function toggleAdminTable() {
	var table = document.getElementById('admin-submissions-table');
	var use = document.getElementById('admin-table-toggle').querySelector('use');
	if (table.style.display === 'none') {
		table.style.display = 'block';
		use.setAttribute('href', '/static/sprites.svg#disabled-task');
	} else {
		table.style.display = 'none';
		use.setAttribute('href', '/static/sprites.svg#inspect');
	}
}

function sortAdminTable() {
	var sortBy = document.getElementById('sort-select').value;
	var list = document.getElementById('admin-submissions-list');
	var items = Array.from(list.getElementsByTagName('li'));
	items.sort(function (a, b) {
		if (sortBy === 'username') return a.dataset.username.localeCompare(b.dataset.username);
		if (sortBy === 'score') return parseInt(a.dataset.score) - parseInt(b.dataset.score);
		if (sortBy === 'score-desc') return parseInt(b.dataset.score) - parseInt(a.dataset.score);
		if (sortBy === 'result') return parseInt(a.dataset.result) - parseInt(b.dataset.result);
		return 0;
	});
	items.forEach(function (item) { list.appendChild(item); });
}
