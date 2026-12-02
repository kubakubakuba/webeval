// admin_editor.html
let textarea = document.getElementById('code');
let currentTaskId = null;
let originalContent = '';

let editor = CodeMirror(document.getElementById("codeMirror"), {
	lineNumbers: true,
	mode: "toml",
	lineWrapping: true,
	viewportMargin: Infinity,
	theme: pageData().theme || "default",
	value: '',
	readOnly: true
});

editor.setSize("auto", "auto");

function loadTask() {
	const selector = document.getElementById('taskSelector');
	const taskId = selector.value;
	
	if (!taskId) {
		editor.setValue('');
		editor.setOption('readOnly', true);
		currentTaskId = null;
		originalContent = '';
		return;
	}

	currentTaskId = taskId;

	// Load task file content
	fetch('/admin/editor/load/' + taskId)
		.then(response => response.json())
		.then(data => {
			if (data.error) {
				alert('Error loading task: ' + data.error);
				return;
			}
			originalContent = data.content;
			editor.setValue(data.content);
			editor.setOption('readOnly', false);
		})
		.catch(error => {
			alert('Error loading task: ' + error);
		});
}

function saveFile() {
	if (!currentTaskId) {
		alert('Please select a task first');
		return;
	}

	if (!confirm('Are you sure you want to save changes to this task file? This will overwrite the current file.')) {
		return;
	}

	const content = editor.getValue();
	const formData = new FormData();
	formData.append('content', content);

	fetch('/admin/editor/save/' + currentTaskId, {
		method: 'POST',
		body: formData
	})
	.then(response => response.json())
	.then(data => {
		if (data.error) {
			alert('Error saving file: ' + data.error);
		} else {
			alert('File saved successfully!');
			originalContent = content;
		}
	})
	.catch(error => {
		alert('Error saving file: ' + error);
	});
}

function resetCode() {
	if (!currentTaskId) {
		alert('Please select a task first');
		return;
	}

	if (confirm('Reset to the last saved version?')) {
		editor.setValue(originalContent);
	}
}

// Validate the editor content without saving it, and show the task description as students see it
function checkFile() {
	const formData = new FormData();
	formData.append('content', editor.getValue());
	fetch('/admin/editor/check', { method: 'POST', body: formData })
		.then(response => response.json())
		.then(result => {
			document.getElementById('check-result').hidden = false;
			const errors = document.getElementById('check-errors');
			const preview = document.getElementById('check-preview');
			if (result.error) {
				alert('Error: ' + result.error);
				return;
			}
			if (!result.valid) {
				const list = document.getElementById('check-error-list');
				list.replaceChildren(...result.errors.map(text => {
					const item = document.createElement('li');
					item.textContent = text;
					return item;
				}));
				errors.hidden = false;
				preview.hidden = true;
				return;
			}
			errors.hidden = true;
			preview.hidden = false;
			document.getElementById('preview-name').textContent = result.name;
			const parts = [
				result.language + ' solution',
				result.testcases.length + ' testcases (' + result.testcases.filter(t => t.private).length + ' private)',
				'score from testcase "' + result.scoring_testcase + '"',
			];
			if (result.template) {
				parts.push('template ' + result.template + (result.template_exists ? '' : ' (MISSING in the templates directory)'));
			}
			if (result.submit_start) parts.push('opens ' + new Date(result.submit_start).toLocaleString());
			if (result.submit_end) parts.push('closes ' + new Date(result.submit_end).toLocaleString());
			document.getElementById('preview-summary').textContent = parts.join(' \u00b7 ');
			// Markdown rendered by the server; the CSP keeps any script in it from running
			const description = document.getElementById('preview-description');
			description.innerHTML = result.description_html;
			if (typeof window.renderMathInElement === 'function') {
				window.renderMathInElement(description);
			}
		})
		.catch(error => alert('Error checking the file: ' + error));
}

// --- testing a solution with the saved task file -------------------------------------------------

const solutionEditor = CodeMirror(document.getElementById('solutionMirror'), {
	lineNumbers: true,
	mode: 'gas',
	lineWrapping: true,
	viewportMargin: Infinity,
	theme: pageData().theme || 'default',
	value: ''
});
solutionEditor.setSize('auto', 'auto');
let testTimer = null;

function selectedTask() {
	if (!currentTaskId) {
		alert('Please select a task first');
	}
	return currentTaskId;
}

function loadTemplateSolution() {
	const taskId = selectedTask();
	if (!taskId) return;
	fetch('/admin/editor/template/' + taskId)
		.then(response => response.json())
		.then(data => {
			if (data.error) {
				alert('Error: ' + data.error);
			} else {
				solutionEditor.setValue(data.code || '');
			}
		});
}

function showTestStatus(text, link) {
	const status = document.getElementById('test-status');
	status.textContent = text + ' ';
	if (link) {
		const a = document.createElement('a');
		a.href = link;
		a.textContent = 'Source and log';
		status.appendChild(a);
	}
}

function pollTest(submissionId) {
	fetch('/submission/' + submissionId + '/status')
		.then(response => response.json())
		.then(state => {
			let text = '#' + submissionId + ': ' + state.result_name;
			if (state.queue_position > 0) text += ' (' + state.queue_position + ' ahead)';
			if (state.score !== null) text += ', score ' + state.score;
			showTestStatus(text, state.is_pending ? null : '/submission/' + submissionId);
			if (state.is_pending) {
				testTimer = setTimeout(() => pollTest(submissionId), 2000);
			}
		})
		.catch(() => { testTimer = setTimeout(() => pollTest(submissionId), 5000); });
}

function testSolution() {
	const taskId = selectedTask();
	if (!taskId) return;
	if (editor.getValue() !== originalContent &&
			!confirm('The task file has unsaved changes; the evaluator uses the saved file. Evaluate anyway?')) {
		return;
	}
	clearTimeout(testTimer);
	const formData = new FormData();
	formData.append('code', solutionEditor.getValue());
	fetch('/admin/editor/test/' + taskId, { method: 'POST', body: formData })
		.then(response => response.json())
		.then(data => {
			if (data.error) {
				showTestStatus('Error: ' + data.error);
				return;
			}
			showTestStatus('#' + data.submission_id + ': queued');
			pollTest(data.submission_id);
		})
		.catch(error => showTestStatus('Error: ' + error));
}
