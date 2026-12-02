// profile.html: editor theme preview and saving, organization selection
(function () {
	var data = pageData();

	var sampleCode = [
		'//cache pragma',
		'#pragma cache:lru,1,1,1,wb',
		'',
		'.option norelax',
		'',
		'.globl    array_size',
		'.globl    array_start',
		'',
		'.text',
		'.globl _start',
		'',
		'_start:',
		'',
		'\tla   a0, array_start',
		'\tla   a1, array_size',
		'\tlw   a1, 0(a1) // number of elements in the array',
		'',
		'//your code here',
		'',
		'end_loop:',
		'\tfence           // flush cache memory',
		'\tebreak          // stop the simulator',
		'\tj end_loop',
		'',
		'.data',
		'',
		'array_size:',
		'.word\t15',
		'array_start:',
		'.word\t5, 3, 4, 1, 15, 8, 9, 2, 10, 6, 11, 1, 6, 9, 12'
	].join('\n');

	var preview = document.getElementById('themePreviewEditor');
	var selector = document.getElementById('theme-selector');
	var saveButton = document.getElementById('save-theme-btn');
	if (preview && window.CodeMirror) {
		var themeEditor = CodeMirror(preview, {
			value: sampleCode,
			mode: 'gas',
			lineNumbers: true,
			theme: data.theme || 'default',
			readOnly: false
		});
		if (selector) {
			selector.addEventListener('change', function () {
				themeEditor.setOption('theme', this.value);
			});
		}
	}
	if (saveButton && selector) {
		saveButton.addEventListener('click', function () {
			fetch('/profile/theme/' + encodeURIComponent(selector.value), { method: 'POST' })
				.then(function (response) {
					if (!response.ok) throw new Error(response.status);
					alert('Theme saved successfully!');
				})
				.catch(function () { alert('Error saving theme. Please try again.'); });
		});
	}

	// Organization selection (select2 + jQuery, only when the page loads them)
	if (window.jQuery && jQuery.fn.select2 && jQuery('.country-select').length) {
		var $ = window.jQuery;
		var organizations = [];
		$.getJSON(data.organizations, function (json) {
			organizations = json;
			var countries = Array.from(new Set(organizations.map(function (o) { return o.country; }))).sort();
			$('.country-select').select2({
				data: countries.map(function (country) { return { id: country, text: country }; })
			});
		});
		$('.country-select').on('change', function () {
			var country = $(this).val();
			var universities = organizations
				.filter(function (o) { return o.country === country; })
				.sort(function (a, b) { return a.name.localeCompare(b.name); });
			$('.university-select').prop('disabled', false).empty().select2({
				data: universities.map(function (u) { return { id: u.name, text: u.name }; })
			});
		});
	}
})();
