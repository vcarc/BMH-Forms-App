// Portuguese inline validation for forms marked data-validate.
// The browser still decides what is valid (required, type, min/max, minlength, pattern, as written in the template); only the message is
// shown here, in red under the field, instead of the browser's own tooltip in its interface language. The form becomes novalidate only when
// this script runs, so without it the browser's validation still applies. An invalid submission is stopped before the page's own submit
// handlers run, so no loading state starts. The server validates everything again.
(function () {
    const ERROR_CLASS = 'text-red-500';

    function messageFor(field) {
        const v = field.validity;
        if (field.dataset.messageRequired && v.valueMissing) return field.dataset.messageRequired;
        if (v.valueMissing) {
            if (field.type === 'file') return 'Selecione um arquivo.';
            if (field.tagName === 'SELECT') return 'Selecione pelo menos uma opção.';
            if (field.type === 'email') return 'Digite o email.';
            if (field.type === 'password') return 'Digite a senha.';
            return 'Preencha este campo.';
        }
        if (v.typeMismatch && field.type === 'email') return 'Digite um email válido.';
        if (v.tooShort) return `Use pelo menos ${field.minLength} caracteres.`;
        if (v.rangeUnderflow || v.rangeOverflow) {
            if (field.min !== '' && field.max !== '') return `Informe um valor entre ${field.min} e ${field.max}.`;
            return v.rangeUnderflow ? `Informe um valor maior ou igual a ${field.min}.` : `Informe um valor menor ou igual a ${field.max}.`;
        }
        if (v.badInput || v.stepMismatch) return 'Informe um número válido.';
        return 'Verifique este campo.';
    }

    // An existing helper (aria-describedby) turns red and keeps its own text; otherwise a message goes under the field, or under the element
    // that holds it (password toggle, custom dropdown, file button) when that is marked data-validation-anchor.
    function show(field, text) {
        const helper = field.getAttribute('aria-describedby') && document.getElementById(field.getAttribute('aria-describedby'));
        if (helper) {
            helper.dataset.idleClass ??= helper.className;
            helper.classList.remove('text-gray-500', 'text-gray-600');
            helper.classList.add(ERROR_CLASS);
            helper.setAttribute('role', 'alert');
            return;
        }
        let message = field.validationNote;
        if (!message) {
            message = document.createElement('p');
            message.className = `mt-1 text-sm ${ERROR_CLASS}`;
            message.setAttribute('role', 'alert');
            message.dataset.validationMessage = field.name || field.id;
            // A hidden select is driven by a custom dropdown: the message goes under the dropdown.
            const anchor = (field.tagName === 'SELECT' && field.offsetParent === null && field.parentElement)
                || field.closest('[data-validation-anchor]') || field.closest('.password-field-container') || field;
            anchor.insertAdjacentElement('afterend', message);
            field.validationNote = message;
        }
        message.textContent = text;
        message.hidden = false;
    }

    function clear(field) {
        const helper = field.getAttribute('aria-describedby') && document.getElementById(field.getAttribute('aria-describedby'));
        if (helper && helper.dataset.idleClass !== undefined) {
            helper.className = helper.dataset.idleClass;
            delete helper.dataset.idleClass;
            helper.removeAttribute('role');
        }
        if (field.validationNote) field.validationNote.hidden = true;
    }

    function fields(form) {
        return Array.from(form.elements).filter(field => field.willValidate);
    }

    function prepare(form) {
        form.noValidate = true;
        for (const field of fields(form)) {
            const reset = () => { if (field.checkValidity()) clear(field); };
            field.addEventListener('input', reset);
            field.addEventListener('change', reset);
        }
    }

    document.addEventListener('submit', event => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || !form.hasAttribute('data-validate')) return;
        const invalid = fields(form).filter(field => !field.checkValidity());
        fields(form).forEach(field => { if (field.checkValidity()) clear(field); });
        if (!invalid.length) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        invalid.forEach(field => show(field, messageFor(field)));
        const first = invalid.find(field => field.type !== 'hidden' && field.offsetParent !== null);
        if (first) first.focus();
    }, true);

    function init() {
        document.querySelectorAll('form[data-validate]').forEach(prepare);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
