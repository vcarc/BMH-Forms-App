/**
 * LoadingStateManager - Utility for managing button loading states
 * Replaces scattered "enviando" implementations across templates
 */
class LoadingStateManager {
    constructor() {
        this.activeStates = new Map();
    }

    /**
     * Set loading state for a button
     * @param {string|HTMLElement} buttonSelector - CSS selector or button element
     * @param {boolean} isLoading - Whether to show loading state
     * @param {Object} options - Configuration options
     */
    setButtonLoading(buttonSelector, isLoading, options = {}) {
        const button = typeof buttonSelector === 'string' 
            ? document.querySelector(buttonSelector) 
            : buttonSelector;
            
        if (!button) {
            console.warn('LoadingStateManager: Button not found', buttonSelector);
            return;
        }

        const defaults = {
            loadingText: 'Enviando...',
            disabledClasses: ['opacity-50', 'cursor-not-allowed'],
            spinnerClasses: ['animate-spin', 'w-4', 'h-4', 'border-2', 'border-current', 'border-t-transparent', 'rounded-full'],
            showSpinner: true,
            restoreText: true
        };

        const config = { ...defaults, ...options };
        const buttonId = button.id || `btn-${Date.now()}`;
        
        if (isLoading) {
            // Store original state
            this.activeStates.set(buttonId, {
                originalText: button.textContent,
                originalDisabled: button.disabled,
                originalClasses: Array.from(button.classList)
            });

            // Set loading state
            button.disabled = true;
            button.classList.add(...config.disabledClasses);
            
            if (config.showSpinner) {
                const spinner = this.createSpinner(config.spinnerClasses);
                button.innerHTML = `${spinner} ${config.loadingText}`;
            } else {
                button.textContent = config.loadingText;
            }
        } else {
            // Restore original state
            const originalState = this.activeStates.get(buttonId);
            if (originalState) {
                button.disabled = originalState.originalDisabled;
                button.className = originalState.originalClasses.join(' ');
                
                if (config.restoreText) {
                    button.textContent = originalState.originalText;
                }
                
                this.activeStates.delete(buttonId);
            }
        }
    }

    /**
     * Create a spinner element
     * @param {Array} classes - CSS classes for the spinner
     * @returns {string} HTML string for spinner
     */
    createSpinner(classes) {
        return `<span class="${classes.join(' ')}" style="margin-right: 8px;"></span>`;
    }

    /**
     * Handle form submission with loading state
     * @param {string|HTMLElement} formSelector - Form selector or element
     * @param {string|HTMLElement} buttonSelector - Submit button selector or element
     * @param {Object} options - Configuration options
     */
    handleFormSubmission(formSelector, buttonSelector, options = {}) {
        const form = typeof formSelector === 'string' 
            ? document.querySelector(formSelector) 
            : formSelector;
            
        if (!form) {
            console.warn('LoadingStateManager: Form not found', formSelector);
            return;
        }

        form.addEventListener('submit', () => {
            const button = typeof buttonSelector === 'string'
                ? form.querySelector(buttonSelector)
                : buttonSelector;
            if (button) {
                this.setButtonLoading(button, true, options);
            }
        });
    }

    /**
     * Enhanced loading state with spinner and text elements
     * @param {HTMLElement} button - Button element
     * @param {HTMLElement} spinner - Spinner element
     * @param {HTMLElement} textElement - Text element
     * @param {boolean} isLoading - Loading state
     * @param {string} loadingText - Text to show when loading
     */
    setLoadingState(button, spinner, textElement, isLoading, loadingText = 'Enviando...') {
        if (isLoading) {
            button.disabled = true;
            button.classList.add('opacity-75', 'cursor-not-allowed');
            if (spinner) spinner.classList.remove('hidden');
            if (textElement) {
                if (textElement.dataset.idleText === undefined) textElement.dataset.idleText = textElement.textContent;
                textElement.textContent = loadingText;
            }
        } else {
            button.disabled = false;
            button.classList.remove('opacity-75', 'cursor-not-allowed');
            if (spinner) spinner.classList.add('hidden');
            if (textElement && textElement.dataset.idleText !== undefined) {
                textElement.textContent = textElement.dataset.idleText;
                delete textElement.dataset.idleText;
            }
        }
    }

    /**
     * Auto-initialize from data attributes
     * Looks for elements with data-loading-manager attributes
     */
    autoInit() {
        // Handle forms with data-loading-form attribute
        document.querySelectorAll('[data-loading-form]').forEach(form => {
            const buttonSelector = form.getAttribute('data-loading-button') || 'button[type="submit"]';
            const options = this.parseDataOptions(form);
            this.handleFormSubmission(form, buttonSelector, options);
        });

        // Handle individual buttons with data-loading-button attribute
        document.querySelectorAll('[data-loading-button]').forEach(button => {
            const options = this.parseDataOptions(button);
            button.addEventListener('click', () => {
                this.setButtonLoading(button, true, options);
            });
        });
    }

    /**
     * Parse configuration from data attributes
     * @param {HTMLElement} element - Element to parse
     * @returns {Object} Configuration object
     */
    parseDataOptions(element) {
        const options = {};
        
        if (element.hasAttribute('data-loading-text')) {
            options.loadingText = element.getAttribute('data-loading-text');
        }
        
        if (element.hasAttribute('data-no-spinner')) {
            options.showSpinner = false;
        }
        
        if (element.hasAttribute('data-disabled-classes')) {
            options.disabledClasses = element.getAttribute('data-disabled-classes').split(' ');
        }

        return options;
    }

    /**
     * Reset all active loading states
     */
    resetAll() {
        this.activeStates.forEach((state, buttonId) => {
            const button = document.getElementById(buttonId);
            if (button) {
                this.setButtonLoading(button, false);
            }
        });
        this.activeStates.clear();
    }
}

// Create global instance
const loadingStateManager = new LoadingStateManager();

// Auto-initialize on DOM content loaded
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        loadingStateManager.autoInit();
    });
} else {
    loadingStateManager.autoInit();
}

// Export for global access
window.LoadingStateManager = LoadingStateManager;
window.loadingStateManager = loadingStateManager; 