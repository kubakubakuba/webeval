// verify.html, newpassword.html: the code inputs (paste the whole code, move between the parts)
const inputs = Array.from(document.querySelectorAll('.verification-input'));

function cleanInput(value) {
	return value.replace(/[^a-zA-Z0-9]/g, "").toUpperCase();
}

document.getElementById('verification').addEventListener('paste', (e) => {
	e.preventDefault();
	const pasteData = e.clipboardData.getData('text');
	let cleanedData = cleanInput(pasteData);

	inputs.forEach((input, index) => {
		const chunk = cleanedData.substring(index * 2, index * 2 + 2);
		if (chunk) {
			input.value = chunk;
		}
	});

	const nextIndex = Math.min(cleanedData.length / 2, inputs.length);
	if (nextIndex < inputs.length) {
		inputs[nextIndex].focus();
	}
});

inputs.forEach((input, index) => {
	input.addEventListener('input', (e) => {
		let value = input.value;
		value = cleanInput(value);
		input.value = value;

		if (value.length === 2 && index < inputs.length - 1) {
			inputs[index + 1].focus();
		}
	});

	input.addEventListener('keydown', (e) => {
		if (e.key === 'Backspace' && !input.value && index > 0) {
			inputs[index - 1].focus();
		}
	});
});
