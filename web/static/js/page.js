// Behaviour shared by all pages, driven by data-* attributes instead of inline event handlers
// (the Content-Security-Policy does not allow inline scripts):
//
//   data-href="/url"              go to the URL
//   data-post="/url"              POST to the URL (with the CSRF token, see csrf.js)
//   data-submit="formId"          submit the form with this id ("closest": the enclosing form)
//   data-back                     go back in the history
//   data-copy="text"              copy the text to the clipboard
//   data-copy-from="id"           copy the text of the element with this id
//   data-call="name"              call window[name](element, event)
//   data-change="name"            call window[name](element, event) when the value changes
//   data-confirm="question"       ask before any of the above, or before a form is submitted by
//                                 this submit button
//
// In data-href and data-post, {id} is replaced by the (trimmed, URL-encoded) value of the element
// with that id, e.g. data-post="/admin/ban/{ban-user-selector}".
//
// Page data rendered by the server is read with pageData() from <script type="application/json" id="page-data">.
(function () {
	window.pageData = function () {
		var element = document.getElementById('page-data');
		return element ? JSON.parse(element.textContent) : {};
	};

	function fillUrl(template) {
		return template.replace(/\{([A-Za-z0-9_-]+)\}/g, function (match, id) {
			var element = document.getElementById(id);
			return element ? encodeURIComponent((element.value || '').trim()) : '';
		});
	}

	window.copyText = function (text) {
		if (navigator.clipboard && window.isSecureContext) {
			return navigator.clipboard.writeText(text);
		}
		var area = document.createElement('textarea');
		area.value = text;
		area.style.position = 'fixed';
		area.style.opacity = '0';
		document.body.appendChild(area);
		area.select();
		try { document.execCommand('copy'); } finally { document.body.removeChild(area); }
		return Promise.resolve();
	};

	function run(element, event) {
		var data = element.dataset;
		if (data.confirm && !window.confirm(data.confirm)) return;
		if (data.href !== undefined) {
			window.location.href = fillUrl(data.href);
		} else if (data.post !== undefined) {
			window.postTo(fillUrl(data.post));
		} else if (data.submit !== undefined) {
			var form = data.submit === 'closest' ? element.closest('form') : document.getElementById(data.submit);
			if (form) {
				if (form.requestSubmit) form.requestSubmit(); else form.submit();
			}
		} else if (data.back !== undefined) {
			window.history.back();
		} else if (data.copy !== undefined || data.copyFrom !== undefined) {
			var source = data.copyFrom !== undefined ? document.getElementById(data.copyFrom) : null;
			var text = source ? source.textContent.trim() : data.copy;
			window.copyText(text).then(function () {
				var previous = element.innerHTML;
				element.textContent = element.children.length ? '\u2713' : 'Copied!';
				setTimeout(function () { element.innerHTML = previous; }, 1500);
			}, function () { alert('Copying failed, please copy the text by hand.'); });
		} else if (data.call && typeof window[data.call] === 'function') {
			window[data.call](element, event);
		}
	}

	document.addEventListener('click', function (event) {
		var element = event.target.closest('[data-href], [data-post], [data-submit], [data-back], [data-copy], [data-copy-from], [data-call]');
		if (!element || element.disabled) return;
		// a real link or form control inside a clickable card keeps its own behaviour
		var control = event.target.closest('a[href]:not([href="#"]), input, select, textarea, label');
		if (control && control !== element && element.contains(control)) return;
		// the action replaces the default of links (href="#") and of buttons inside forms; closest()
		// picks the innermost element, so a button inside a clickable card runs only its own action
		event.preventDefault();
		run(element, event);
	});

	document.addEventListener('submit', function (event) {
		var button = event.submitter;
		if (button && button.dataset.confirm && !window.confirm(button.dataset.confirm)) {
			event.preventDefault();
		}
	});

	document.addEventListener('change', function (event) {
		var element = event.target.closest('[data-change]');
		if (element && typeof window[element.dataset.change] === 'function') {
			window[element.dataset.change](element, event);
		}
	});

	document.addEventListener('DOMContentLoaded', function () {
		// KaTeX (deferred scripts run before DOMContentLoaded)
		if (typeof window.renderMathInElement === 'function') {
			window.renderMathInElement(document.body);
		}
		// Bootstrap tooltips
		if (window.bootstrap) {
			document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(function (element) {
				new window.bootstrap.Tooltip(element);
			});
		}
	});
})();
