/**
 * FormSubmissionHandler Utility
 * Combines rate limiting, reCAPTCHA, loading states, and form submission
 * Replaces repeated inline JavaScript across auth templates
 */

const formSubmissionDebug = window.debugLogger || { log: () => {}, warn: () => {}, info: () => {}, error: (...a) => console.error(...a) };

// Import CountdownTimer component (using absolute path for browser ES6 modules)
import { CountdownTimer } from '../components/CountdownTimer.js';

/**
 * Rate Limiter Component
 * Handles countdown timer for rate-limited forms
 * Uses the reusable CountdownTimer component
 */
class RateLimiter {
    constructor(form) {
        this.form = form;
        this.isRateLimited = form.getAttribute('data-rate-limited') === 'true';
        this.remainingMinutes = parseInt(form.getAttribute('data-remaining-minutes')) || 0;
        this.remainingSeconds = parseInt(form.getAttribute('data-remaining-seconds')) || 0;
        this.countdown = document.getElementById('countdown');
        this.submitBtn = form.querySelector('[type="submit"]');
        this.buttonText = this.submitBtn.querySelector('span') || this.submitBtn;
        this.countdownTimer = null;

        if (this.isRateLimited && this.countdown) {
            this.startCountdown();
        }
    }

    startCountdown() {
        if (!this.countdown) return;

        // Use the reusable CountdownTimer component
        this.countdownTimer = new CountdownTimer(
            this.countdown,
            this.remainingMinutes,
            this.remainingSeconds,
            {
                format: (m, s) => {
                    // Format time as MM:SS (same as before)
                    return m + ':' + String(s).padStart(2, '0');
                },
                onComplete: () => {
                    // Time's up - enable form
                    this.enableForm();
                }
            }
        );

        // Start the countdown
        this.countdownTimer.start();
    }

    enableForm() {
        if (this.submitBtn) {
            this.submitBtn.disabled = false;
            this.submitBtn.className = this.submitBtn.className.replace(/\bopacity-\d+\b/g, '').replace(/\bcursor-not-allowed\b/g, '');
            
            // Restore original button text based on form context
            const buttonTextContent = this.getOriginalButtonText();
            this.buttonText.innerHTML = buttonTextContent;
        }

        // Enable other form inputs
        this.form.querySelectorAll('input').forEach(input => {
            input.disabled = false;
        });

        // Enable password toggle if exists
        const toggleBtn = this.form.querySelector('.password-toggle-btn');
        if (toggleBtn) {
            toggleBtn.disabled = false;
        }
    }

    getOriginalButtonText() {
        // Try to determine original button text based on form context
        const formId = this.form.id;
        if (formId.includes('login')) return 'Entrar';
        if (formId.includes('forgot')) return 'Enviar Link de Recuperação';
        if (formId.includes('register') || formId.includes('criar')) return 'Criar Conta';
        return 'Enviar'; // fallback
    }

    cleanup() {
        if (this.countdownTimer) {
            this.countdownTimer.cleanup();
        }
    }
}

/**
 * reCAPTCHA Handler Component
 * Manages reCAPTCHA v3 integration
 */
class RecaptchaHandler {
    constructor(form, action = 'submit') {
        this.form = form;
        this.requiresCaptcha = form.getAttribute('data-requires-captcha') === 'true';
        this.siteKey = form.getAttribute('data-captcha-site-key');
        this.action = action;
        this.tokenInput = form.querySelector('#recaptchaToken');
        this.scriptLoadTimeout = 8000;
        this.scriptPollInterval = 150;
        this.scriptReadyPromise = null;
        this.errorMessageElement = null;
    }

    async waitForGrecaptcha() {
        if (typeof grecaptcha !== 'undefined') {
            return grecaptcha;
        }

        if (!this.requiresCaptcha) {
            return null;
        }

        if (!this.scriptReadyPromise) {
            this.scriptReadyPromise = new Promise((resolve, reject) => {
                const startTime = Date.now();

                const checkScript = () => {
                    if (typeof grecaptcha !== 'undefined') {
                        resolve(grecaptcha);
                        return;
                    }

                    if (Date.now() - startTime >= this.scriptLoadTimeout) {
                        reject(new Error('reCAPTCHA script did not load in time'));
                        return;
                    }

                    setTimeout(checkScript, this.scriptPollInterval);
                };

                checkScript();
            }).catch((error) => {
                // Reset promise so future attempts can retry
                this.scriptReadyPromise = null;
                throw error;
            });
        }

        return this.scriptReadyPromise;
    }

    getOrCreateErrorElement() {
        if (this.errorMessageElement) {
            return this.errorMessageElement;
        }

        const messageEl = document.createElement('p');
        messageEl.className = 'mt-2 text-sm text-red-600 recaptcha-inline-error';
        messageEl.setAttribute('role', 'alert');
        messageEl.style.display = 'none';

        const submitBtn = this.form.querySelector('[type="submit"]');
        if (submitBtn) {
            submitBtn.insertAdjacentElement('beforebegin', messageEl);
        } else {
            this.form.appendChild(messageEl);
        }

        this.errorMessageElement = messageEl;
        return messageEl;
    }

    showError(message) {
        if (!this.requiresCaptcha) return;
        const el = this.getOrCreateErrorElement();
        el.textContent = message;
        el.style.display = 'block';
    }

    clearError() {
        if (this.errorMessageElement) {
            this.errorMessageElement.textContent = '';
            this.errorMessageElement.style.display = 'none';
        }
    }

    async executeRecaptcha() {
        if (!this.requiresCaptcha) {
            return true;
        }

        if (!this.siteKey) {
            formSubmissionDebug.error('reCAPTCHA site key missing on form');
            this.showError('Configuração de segurança indisponível. Tente novamente mais tarde.');
            return false;
        }

        try {
            const grecaptchaInstance = await this.waitForGrecaptcha();

            if (!grecaptchaInstance) {
                this.showError('Não foi possível carregar a verificação de segurança. Atualize a página.');
                return false;
            }

            const token = await new Promise((resolve, reject) => {
                grecaptchaInstance.ready(() => {
                    grecaptchaInstance.execute(this.siteKey, { action: this.action })
                        .then(resolve)
                        .catch(reject);
                });
            });

            if (!token) {
                throw new Error('Empty reCAPTCHA token returned');
            }

            if (this.tokenInput) {
                this.tokenInput.value = token;
            }

            this.clearError();
            return true;
        } catch (error) {
            formSubmissionDebug.error('reCAPTCHA error:', error);
            this.showError('Falha na verificação de segurança. Atualize a página e tente novamente.');
            return false;
        }
    }
}

/**
 * Main Form Submission Handler
 * Orchestrates rate limiting, reCAPTCHA, loading states, and submission
 */
export class FormSubmissionHandler {
    constructor(formSelector, options = {}) {
        this.form = typeof formSelector === 'string' 
            ? document.querySelector(formSelector) 
            : formSelector;

        if (!this.form) {
            formSubmissionDebug.warn('Form not found', formSelector);
            return;
        }

        // Configuration
        this.options = {
            captchaAction: 'submit',
            loadingText: 'Enviando...',
            enableTimeout: 10000, // Re-enable button after 10 seconds as fallback
            autoSubmit: true, // Whether to auto-submit after processing
            ...options
        };

        // Components
        this.rateLimiter = new RateLimiter(this.form);
        this.recaptcha = new RecaptchaHandler(this.form, this.options.captchaAction);
        this.loadingManager = window.loadingStateManager;

        // Elements
        this.submitBtn = this.form.querySelector('[type="submit"]');
        this.buttonText = this.submitBtn?.querySelector('span') || this.submitBtn;
        // A page loaded during a cooldown shows the countdown in the button.
        this.originalButtonText = this.rateLimiter.isRateLimited
            ? this.rateLimiter.getOriginalButtonText()
            : this.buttonText?.textContent || 'Enviar';

        // State
        this.isProcessing = false;
        this.timeoutId = null;

        this.init();
    }

    init() {
        if (!this.submitBtn) {
            formSubmissionDebug.warn('Submit button not found');
            return;
        }

        // Don't attach handler if form is rate limited. Login still needs it: it is submitted after the countdown,
        // when its token may be old (the button stays disabled until then).
        if (this.rateLimiter.isRateLimited && !this.form.hasAttribute('data-csrf-url')) {
            return;
        }

        this.attachEventListener();
    }

    attachEventListener() {
        this.form.addEventListener('submit', (e) => this.handleSubmit(e));
    }

    async handleSubmit(e) {
        e.preventDefault();

        // Prevent double submission
        if (this.isProcessing) {
            return;
        }

        this.isProcessing = true;
        this.setLoadingState(true);

        try {
            await this.refreshCsrfToken();

            // Execute reCAPTCHA if required
            const recaptchaSuccess = await this.recaptcha.executeRecaptcha();
            
            if (!recaptchaSuccess) {
                throw new Error('reCAPTCHA verification failed');
            }

            // Call custom handler if provided
            if (this.options.customHandler) {
                await this.options.customHandler(this.form);
            } else if (this.options.autoSubmit) {
                // Submit the form
                this.form.submit();
                return; // Don't reset loading state on successful submission
            }

        } catch (error) {
            formSubmissionDebug.error('Form submission error:', error);
            this.setLoadingState(false);
            this.isProcessing = false;
        }

        // Set timeout to re-enable button as fallback
        this.setFallbackTimeout();
    }

    // Forms with data-csrf-url (login) may have been open longer than the token or the session lives, so each submission
    // first gets a current token. If that fails, nothing is sent and what was typed stays in the form.
    async refreshCsrfToken() {
        const url = this.form.getAttribute('data-csrf-url');
        if (!url) return;
        this.showSubmitError('');
        // AbortController rather than AbortSignal.timeout, which older browsers lack and would then be unable to log in.
        const abort = new AbortController();
        const timer = setTimeout(() => abort.abort(), 10000);
        try {
            const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store', signal: abort.signal });
            const token = response.ok && (await response.json()).csrf_token;
            if (!token) throw new Error(`No CSRF token (HTTP ${response.status})`);
            this.form.querySelector('input[name="csrf_token"]').value = token;
        } catch (error) {
            this.showSubmitError('Não foi possível entrar no momento. Tente novamente.');
            throw error;
        } finally {
            clearTimeout(timer);
        }
    }

    showSubmitError(message) {
        if (!this.submitError) {
            this.submitError = document.createElement('p');
            this.submitError.className = 'mt-2 text-sm text-red-600';
            this.submitError.setAttribute('role', 'alert');
            this.submitBtn.insertAdjacentElement('beforebegin', this.submitError);
        }
        this.submitError.textContent = message;
    }

    setLoadingState(loading) {
        if (!this.submitBtn) return;

        if (loading) {
            this.submitBtn.disabled = true;
            this.submitBtn.classList.add('opacity-75', 'cursor-not-allowed');
            if (this.buttonText) {
                this.buttonText.textContent = this.options.loadingText;
            }
        } else {
            this.submitBtn.disabled = false;
            this.submitBtn.classList.remove('opacity-75', 'cursor-not-allowed');
            if (this.buttonText) {
                this.buttonText.textContent = this.originalButtonText;
            }
        }
    }

    setFallbackTimeout() {
        this.timeoutId = setTimeout(() => {
            this.setLoadingState(false);
            this.isProcessing = false;
        }, this.options.enableTimeout);
    }

    /**
     * Public API Methods
     */
    
    // Reset the form to initial state
    reset() {
        this.setLoadingState(false);
        this.isProcessing = false;
        if (this.timeoutId) {
            clearTimeout(this.timeoutId);
        }
    }

    // Manually trigger loading state
    setLoading(loading) {
        this.setLoadingState(loading);
        this.isProcessing = loading;
    }

    // Check if form is currently processing
    isFormProcessing() {
        return this.isProcessing;
    }

    // Get form data as object
    getFormData() {
        const formData = new FormData(this.form);
        const data = {};
        for (let [key, value] of formData.entries()) {
            data[key] = value;
        }
        return data;
    }

    // Cleanup resources
    destroy() {
        if (this.rateLimiter) {
            this.rateLimiter.cleanup();
        }
        if (this.timeoutId) {
            clearTimeout(this.timeoutId);
        }
        // Remove event listener
        this.form.removeEventListener('submit', this.handleSubmit);
    }

    /**
     * Static methods for common use cases
     */
    
    // Quick setup for login forms
    static setupLoginForm(formSelector) {
        return new FormSubmissionHandler(formSelector, {
            captchaAction: 'login',
            loadingText: 'Entrando...'
        });
    }

    // Quick setup for registration forms
    static setupRegistrationForm(formSelector) {
        return new FormSubmissionHandler(formSelector, {
            captchaAction: 'register',
            loadingText: 'Criando conta...'
        });
    }

    // Quick setup for password reset forms
    static setupPasswordResetForm(formSelector) {
        return new FormSubmissionHandler(formSelector, {
            captchaAction: 'forgot_password',
            loadingText: 'Enviando...'
        });
    }

    // Setup with custom AJAX handler (for forms that don't do regular submission)
    static setupAjaxForm(formSelector, ajaxHandler, options = {}) {
        return new FormSubmissionHandler(formSelector, {
            autoSubmit: false,
            customHandler: ajaxHandler,
            ...options
        });
    }
}

// Auto-initialize forms with data attributes
document.addEventListener('DOMContentLoaded', () => {
    // Auto-setup forms with data-form-handler attribute
    document.querySelectorAll('[data-form-handler]').forEach(form => {
        const handlerType = form.getAttribute('data-form-handler');
        const options = {};
        
        // Parse additional options from data attributes
        if (form.hasAttribute('data-captcha-action')) {
            options.captchaAction = form.getAttribute('data-captcha-action');
        }
        if (form.hasAttribute('data-loading-text')) {
            options.loadingText = form.getAttribute('data-loading-text');
        }

        switch (handlerType) {
            case 'login':
                FormSubmissionHandler.setupLoginForm(form);
                break;
            case 'register':
                FormSubmissionHandler.setupRegistrationForm(form);
                break;
            case 'password-reset':
                FormSubmissionHandler.setupPasswordResetForm(form);
                break;
            default:
                new FormSubmissionHandler(form, options);
        }
    });
});

 