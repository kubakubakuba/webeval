// submit.html: the code editor, error markers from the last evaluation, draft autosave
const data = pageData();
const textarea = document.getElementById('code');
let templateContent = data.template_code;
let submissionContent = data.submission_code;
if (submissionContent == null) {
	submissionContent = templateContent;
}

const editor = CodeMirror(document.getElementById('codeMirror'), {
	lineNumbers: true,
	mode: data.language === 'c' ? 'text/x-csrc' : 'gas',
	lineWrapping: true,
	viewportMargin: Infinity,
	theme: data.theme || 'default',
	gutters: ['CodeMirror-linenumbers', 'error-gutter'],
	value: submissionContent || ''
});
editor.setSize('auto', 'auto');

// --- error markers -------------------------------------------------------------------------------

// [{line (1-based), message}] from the evaluation log: the integrated assembler ("On line 17 in your
// code:\n<message>") and gcc/as run by make ("submission.c:12:5: error: <message>")
function parseErrors(log) {
	const errors = [];
	let match;
	const assembler = /On line (\d+) in your code:\n(.*)/g;
	while ((match = assembler.exec(log)) !== null) {
		errors.push({ line: parseInt(match[1], 10), message: match[2].trim() });
	}
	const compiler = /(?:^|[\/\s])submission\.[cSs]:(\d+)(?::\d+)?:\s*((?:fatal )?error|warning):\s*(.*)$/gm;
	while ((match = compiler.exec(log)) !== null) {
		errors.push({ line: parseInt(match[1], 10), message: match[2] + ': ' + match[3].trim(), warning: match[2] === 'warning' });
	}
	return errors;
}

function showErrors(errors) {
	const list = document.getElementById('error-list');
	const byLine = new Map();
	errors.forEach(function (error) {
		if (error.line < 1 || error.line > editor.lineCount()) return;
		const messages = byLine.get(error.line) || [];
		messages.push(error);
		byLine.set(error.line, messages);
	});
	byLine.forEach(function (messages, line) {
		const onlyWarnings = messages.every(function (m) { return m.warning; });
		editor.addLineClass(line - 1, 'background', onlyWarnings ? 'warning-line' : 'error-line');
		const marker = document.createElement('span');
		marker.className = 'error-marker';
		marker.textContent = onlyWarnings ? '!' : '●';
		marker.title = messages.map(function (m) { return m.message; }).join('\n');
		editor.setGutterMarker(line - 1, 'error-gutter', marker);
	});
	if (!list || byLine.size === 0) return;
	byLine.forEach(function (messages, line) {
		messages.forEach(function (m) {
			const item = document.createElement('li');
			const link = document.createElement('a');
			link.href = '#';
			link.textContent = 'Line ' + line;
			link.addEventListener('click', function (event) {
				event.preventDefault();
				editor.setCursor({ line: line - 1, ch: 0 });
				editor.scrollIntoView({ line: line - 1, ch: 0 }, 100);
				editor.focus();
			});
			item.appendChild(link);
			item.appendChild(document.createTextNode(': ' + m.message));
			list.appendChild(item);
		});
	});
	document.getElementById('error-panel').hidden = false;
}

if (data.error_log) {
	showErrors(parseErrors(data.error_log));
}

// --- draft autosave --------------------------------------------------------------------------------
// The editor content is kept in the browser (localStorage) while it differs from what the page
// started with, so a rejected upload, a closed tab or an expired session never loses code.

const draftKey = 'webeval-draft:' + data.user_id + ':' + data.task_id;

function readDraft() {
	try {
		return JSON.parse(window.localStorage.getItem(draftKey));
	} catch (e) {
		return null;
	}
}

// only after the user edited the code: opening a page (e.g. an earlier version from the history)
// never replaces or removes a draft by itself
let edited = false;

function writeDraft() {
	if (!edited) return;
	try {
		const code = editor.getValue();
		if (code === submissionContent || code === templateContent) {
			window.localStorage.removeItem(draftKey);
		} else {
			window.localStorage.setItem(draftKey, JSON.stringify({ code: code, saved: Date.now() }));
		}
	} catch (e) {
		// storage full or disabled: no drafts
	}
}

const draft = readDraft();
if (draft && typeof draft.code === 'string') {
	if (draft.code === editor.getValue()) {
		// the draft was uploaded
		window.localStorage.removeItem(draftKey);
	} else {
		document.getElementById('draft-time').textContent = new Date(draft.saved).toLocaleString();
		document.getElementById('draft-banner').hidden = false;
	}
}

function restoreDraft() {
	if (draft && typeof draft.code === 'string') {
		editor.setValue(draft.code);
	}
	document.getElementById('draft-banner').hidden = true;
}

function discardDraft() {
	window.localStorage.removeItem(draftKey);
	document.getElementById('draft-banner').hidden = true;
}

let draftTimer = null;
editor.on('change', function () {
	edited = true;
	clearTimeout(draftTimer);
	draftTimer = setTimeout(writeDraft, 800);
});
window.addEventListener('beforeunload', writeDraft);

// --- buttons ---------------------------------------------------------------------------------------

function submitForm() {
	textarea.value = editor.getValue();
	writeDraft();
	document.getElementById('codeForm').requestSubmit();
}

function resetCode() { // switch between the template and the submission
	editor.setValue(templateContent || '');
	const temp = templateContent;
	templateContent = submissionContent;
	submissionContent = temp;
}
