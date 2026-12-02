// admin_apikeys.html: editing the description of a key
function editDescription(element) {
	var description = prompt('Enter new description for API key:', element.dataset.description || '');
	if (description === null) return;
	var form = document.createElement('form');
	form.method = 'POST';
	form.action = '/admin/apikeys/description/' + encodeURIComponent(element.dataset.keyId);
	var input = document.createElement('input');
	input.type = 'hidden';
	input.name = 'description';
	input.value = description;
	form.appendChild(input);
	document.body.appendChild(form);
	form.submit();
}
