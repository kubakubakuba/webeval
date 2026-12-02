// history.html: compare two submissions
function compareSubmissions() {
	var form = document.getElementById('diff-form');
	var old = form.querySelector('input[name=old]:checked');
	var current = form.querySelector('input[name=new]:checked');
	if (!old || !current) {
		alert('Pick one submission in each column.');
		return;
	}
	if (old.value === current.value) {
		alert('Pick two different submissions.');
		return;
	}
	// the older submission first
	var a = Math.min(+old.value, +current.value), b = Math.max(+old.value, +current.value);
	window.location.href = '/submission/' + a + '/diff/' + b;
}
