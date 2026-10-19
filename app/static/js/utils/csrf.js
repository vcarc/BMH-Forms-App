// Attach Flask-WTF tokens only to same-origin mutations. Loaded before page scripts.
(() => {
    const token = document.querySelector('meta[name="csrf-token"]')?.content;
    if (!token) return;
    const safeMethods = new Set(['GET', 'HEAD', 'OPTIONS', 'TRACE']);
    const originalFetch = window.fetch.bind(window);
    window.fetch = (input, init = {}) => {
        const request = input instanceof Request ? input : null;
        const url = new URL(request ? request.url : input, window.location.href);
        const method = (init.method || request?.method || 'GET').toUpperCase();
        if (url.origin === window.location.origin && !safeMethods.has(method)) {
            const headers = new Headers(init.headers || request?.headers);
            if (!headers.has('X-CSRFToken')) headers.set('X-CSRFToken', token);
            init = { ...init, headers };
        }
        return originalFetch(input, init);
    };

    function protectForm(form) {
        if (form.method.toUpperCase() !== 'POST' ||
            new URL(form.action, location.href).origin !== location.origin) return;
        if (!form.querySelector('input[name="csrf_token"]')) {
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = 'csrf_token';
            input.value = token;
            form.appendChild(input);
        }
    }
    document.addEventListener('submit', event => protectForm(event.target), true);
    // Existing admin actions build forms and call submit() directly (no submit event).
    const nativeSubmit = HTMLFormElement.prototype.submit;
    HTMLFormElement.prototype.submit = function () {
        protectForm(this);
        return nativeSubmit.call(this);
    };
})();
