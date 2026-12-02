// Adds the CSRF token (from <meta name="csrf-token">) to every POST form and same-origin fetch,
// and provides postTo(url) for actions that change state.
(function () {
	var meta = document.querySelector('meta[name="csrf-token"]');
	var token = meta ? meta.getAttribute('content') : '';

	function addToken(form) {
		if ((form.getAttribute('method') || '').toLowerCase() !== 'post') return;
		if (form.querySelector('input[name="csrf_token"]')) return;
		var input = document.createElement('input');
		input.type = 'hidden';
		input.name = 'csrf_token';
		input.value = token;
		form.appendChild(input);
	}

	// form.submit() does not fire the submit event
	var submit = HTMLFormElement.prototype.submit;
	HTMLFormElement.prototype.submit = function () {
		addToken(this);
		return submit.call(this);
	};
	document.addEventListener('submit', function (e) { addToken(e.target); }, true);

	var originalFetch = window.fetch;
	window.fetch = function (resource, init) {
		init = init || {};
		var method = (init.method || 'GET').toUpperCase();
		var url = new URL(typeof resource === 'string' ? resource : resource.url, window.location.href);
		if (method !== 'GET' && method !== 'HEAD' && url.origin === window.location.origin) {
			var headers = new Headers(init.headers || {});
			headers.set('X-CSRFToken', token);
			init.headers = headers;
		}
		return originalFetch(resource, init);
	};

	window.postTo = function (url) {
		var form = document.createElement('form');
		form.method = 'post';
		form.action = url;
		document.body.appendChild(form);
		form.submit();
	};
})();
