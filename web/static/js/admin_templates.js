// Admin templates editor (admin_templates.html)
let textarea = document.getElementById('code');
let currentFilename = null;
let originalContent = '';

let editor = CodeMirror(document.getElementById("codeMirror"), {
	lineNumbers: true,
	mode: "gas",
	lineWrapping: true,
	viewportMargin: Infinity,
	theme: pageData().theme || "default",
	value: '',
	readOnly: true
});

editor.setSize("auto", "auto");

function loadTemplate() {
	const selector = document.getElementById('templateSelector');
	const filename = selector.value;
	
	if (!filename) {
		editor.setValue('');
		editor.setOption('readOnly', true);
		currentFilename = null;
		originalContent = '';
		return;
	}

	currentFilename = filename;

	// Set editor mode based on file extension
	if (filename.endsWith('.c')) {
		editor.setOption('mode', 'text/x-csrc');
	} else {
		editor.setOption('mode', 'gas');
	}

	// Load template file content
	fetch('/admin/templates/load/' + encodeURIComponent(filename))
		.then(response => response.json())
		.then(data => {
			if (data.error) {
				alert('Error loading template: ' + data.error);
				return;
			}
			originalContent = data.content;
			editor.setValue(data.content);
			editor.setOption('readOnly', false);
		})
		.catch(error => {
			alert('Error loading template: ' + error);
		});
}

function createNewTemplate() {
	const input = document.getElementById('newTemplateInput');
	const filename = input.value.trim();

	if (!filename) {
		alert('Please enter a filename');
		return;
	}

	if (!filename.endsWith('.S') && !filename.endsWith('.c')) {
		alert('Filename must end with .S or .c');
		return;
	}

	const formData = new FormData();
	formData.append('filename', filename);

	fetch('/admin/templates/create', {
		method: 'POST',
		body: formData
	})
	.then(response => response.json())
	.then(data => {
		if (data.error) {
			alert('Error creating template: ' + data.error);
		} else {
			alert('Template created successfully!');
			// Add to selector and load it
			const selector = document.getElementById('templateSelector');
			const option = document.createElement('option');
			option.value = data.filename;
			option.text = data.filename;
			
			// Insert alphabetically
			let inserted = false;
			for (let i = 1; i < selector.options.length; i++) {
				if (selector.options[i].value > data.filename) {
					selector.add(option, selector.options[i]);
					inserted = true;
					break;
				}
			}
			if (!inserted) {
				selector.add(option);
			}
			
			selector.value = data.filename;
			input.value = '';
			loadTemplate();
		}
	})
	.catch(error => {
		alert('Error creating template: ' + error);
	});
}

function saveFile() {
	if (!currentFilename) {
		alert('Please select a template first');
		return;
	}

	if (!confirm('Are you sure you want to save changes to this template file? This will overwrite the current file.')) {
		return;
	}

	const content = editor.getValue();
	const formData = new FormData();
	formData.append('content', content);

	fetch('/admin/templates/save/' + encodeURIComponent(currentFilename), {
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
	if (!currentFilename) {
		alert('Please select a template first');
		return;
	}

	if (confirm('Reset to the last saved version?')) {
		editor.setValue(originalContent);
	}
}
