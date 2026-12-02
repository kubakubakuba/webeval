// view.html
const data = pageData();
let submissionContent = data.submission_code;

let editor = CodeMirror(document.getElementById("codeMirror"), {
	lineNumbers: true,
	mode: "gas",
	lineWrapping: true,
	viewportMargin: Infinity,
	value: submissionContent,
	readOnly: true,
	theme: data.theme || "default"
});

editor.setSize("auto", "auto");
