// Modal.js - Pure UI component, NO business logic
class Modal {
    constructor(id) {
        this.modal = document.getElementById(id);
        if (!this.modal) {
            console.error(`Modal: Element with id "${id}" not found`);
            return;
        }
        
        // Core elements
        this.title = this.modal.querySelector('[data-modal-title]');
        this.body = this.modal.querySelector('[data-modal-body]');
        this.confirm = this.modal.querySelector('[data-modal-confirm]');
        this.cancel = this.modal.querySelector('[data-modal-cancel]');
        this.close = this.modal.querySelector('[data-modal-close]');
        
        // Optional template elements (for template-based pattern)
        this.templateContent = this.modal.querySelector('[data-modal-template-content]');
        this.icon = this.modal.querySelector('[data-modal-icon]');
        this.description = this.modal.querySelector('[data-modal-description]');
        this.warning = this.modal.querySelector('[data-modal-warning]');
        this.warningContent = this.modal.querySelector('[data-modal-warning-content]');
        this.inputContainer = this.modal.querySelector('[data-modal-input-container]');
        this.input = this.modal.querySelector('[data-modal-input]');
        this.inputLabel = this.modal.querySelector('[data-modal-input-label]');
        this.dynamicContent = this.modal.querySelector('[data-modal-dynamic-content]');
        
        // If title is a div, we can use innerHTML; if it's an h3, use textContent
        this.titleIsDiv = this.title && this.title.tagName === 'DIV';
        
        // Bind close handlers
        this.close?.addEventListener('click', () => this.hide());
        this.cancel?.addEventListener('click', () => this.hide());
        
        // Escape key handler
        this.keyHandler = (e) => {
            if (e.key === 'Escape' && !this.modal.classList.contains('hidden')) {
                this.hide();
            }
        };
        document.addEventListener('keydown', this.keyHandler);
        
        // Backdrop click handler - close modal when clicking outside the content
        this.modal.addEventListener('click', (e) => {
            if (e.target === this.modal) {
                this.hide();
            }
        });
    }

    show(options = {}) {
        // Reset modal size before showing (unless preserveSize is true)
        if (!options.preserveSize) {
            this._resetModalSize();
        }
        // Reset all optional elements to hidden state first
        this._resetOptionalElements();
        
        // Set title (supports HTML if title is a div, otherwise text only)
        if (options.title && this.title) {
            if (this.titleIsDiv) {
                this.title.innerHTML = options.title;
            } else {
                this.title.textContent = options.title;
            }
        }
        
        // TEMPLATE-BASED PATTERN: Handle optional elements
        if (options.useTemplatePattern !== false && !options.body) {
            // Show template content wrapper
            if (this.templateContent) {
                this.templateContent.classList.remove('hidden');
            }
            
            // Icon
            if (options.iconHTML && this.icon) {
                this.icon.innerHTML = options.iconHTML;
                this.icon.classList.remove('hidden');
            } else if (options.iconType && this.icon) {
                // Icon type provided, generate SVG
                const iconSVG = this._getIconSVG(options.iconType, options.iconColor || 'blue');
                this.icon.innerHTML = iconSVG;
                this.icon.classList.remove('hidden');
            }
            
            // Description
            if (options.description !== undefined && this.description) {
                if (options.description) {
                    // Plain text: the callers put names and emails in it.
                    this.description.textContent = options.description;
                    this.description.classList.remove('hidden');
                } else {
                    this.description.classList.add('hidden');
                }
            }
            
            // Warning box
            if (options.warningText && this.warning && this.warningContent) {
                this.warningContent.innerHTML = options.warningText;
                // Set warning box color classes
                const warningColor = options.warningColor || 'blue';
                this.warning.className = this._getWarningBoxClasses(warningColor);
                // Apply text color to content if it contains text elements
                const textElements = this.warningContent.querySelectorAll('p');
                const textColorClass = this._getWarningTextClasses(warningColor);
                textElements.forEach(el => {
                    if (!el.className.includes('text-')) {
                        el.className = `${el.className} ${textColorClass}`.trim();
                    }
                });
                this.warning.classList.remove('hidden');
            }
            
            // Confirmation input
            if (options.showInput && this.inputContainer && this.input) {
                if (options.inputLabel) {
                    this.inputLabel.innerHTML = options.inputLabel;
                } else if (options.inputText) {
                    this.inputLabel.innerHTML = `Digite <strong>${options.inputText}</strong> para proceder:`;
                }
                if (options.inputPlaceholder) {
                    this.input.placeholder = options.inputPlaceholder;
                }
                if (options.inputText) {
                    this.input.dataset.requiredText = options.inputText;
                }
                if (options.inputId) {
                    this.input.id = options.inputId;
                }
                this.inputContainer.classList.remove('hidden');
            }
            
            // Dynamic content (for forms and complex content)
            if (options.dynamicContent && this.dynamicContent) {
                this.dynamicContent.innerHTML = options.dynamicContent;
                // Hide template content when using dynamic content
                if (this.templateContent) this.templateContent.classList.add('hidden');
            }
        }
        
        // UNIFIED APPROACH: If body HTML is provided, use dynamicContent (preserves template structure)
        if (options.body && this.dynamicContent) {
            this.dynamicContent.innerHTML = options.body;
            // Hide template content when using body HTML
            if (this.templateContent) this.templateContent.classList.add('hidden');
        }
        
        // Set up event delegation for buttons inside body (after content is set)
        if (options.onBodyButtonClick && this.body) {
            // Remove old listener if exists
            if (this.bodyButtonHandler) {
                this.body.removeEventListener('click', this.bodyButtonHandler);
            }
            // Create new handler
            this.bodyButtonHandler = (e) => {
                const button = e.target.closest('button');
                if (button && button.id) {
                    options.onBodyButtonClick(button.id, button, e);
                }
            };
            this.body.addEventListener('click', this.bodyButtonHandler);
        }
        
        // Configure confirm button
        if (this.confirm) {
            if (options.confirmText) {
                this.confirm.textContent = options.confirmText;
            }
            if (options.confirmClass || options.confirmClasses) {
                this.confirm.className = options.confirmClass || options.confirmClasses;
            }
            if (options.hideConfirm) {
                this.confirm.classList.add('hidden');
            } else {
                this.confirm.classList.remove('hidden');
            }
            
            // Register confirm callback
            if (options.onConfirm) {
                this.confirm.onclick = () => {
                    // Validate confirmation input if required
                    if (options.showInput && this.input) {
                        const requiredText = this.input.dataset.requiredText || options.inputText;
                        if (requiredText && !this.validateConfirmationInput(requiredText)) {
                            return false; // Don't close
                        }
                    }
                    
                    const result = options.onConfirm();
                    if (result !== false) {
                        this.hide();
                    }
                };
            } else {
                this.confirm.onclick = null;
            }
        }
        
        // Configure cancel button
        if (this.cancel) {
            if (options.cancelText) {
                this.cancel.textContent = options.cancelText;
            }
            if (options.cancelClass || options.cancelClasses) {
                this.cancel.className = options.cancelClass || options.cancelClasses;
            }
            if (options.hideCancel) {
                this.cancel.classList.add('hidden');
            } else {
                this.cancel.classList.remove('hidden');
            }
        }
        
        // Register onClose callback
        this.onCloseCallback = options.onClose || null;
        
        // Show modal
        this.modal.classList.remove('hidden');
        this.modal.classList.add('flex');
        
        // Auto-focus input if shown
        if (options.showInput && this.input) {
            setTimeout(() => {
                this.input.focus();
            }, 100);
        }
    }
    
    _resetOptionalElements() {
        // Reset all optional elements to hidden
        if (this.templateContent) {
            this.templateContent.classList.add('hidden');
        }
        if (this.icon) {
            this.icon.classList.add('hidden');
            this.icon.innerHTML = '';
        }
        if (this.description) {
            this.description.classList.add('hidden');
            this.description.innerHTML = '';
        }
        if (this.warning) {
            this.warning.classList.add('hidden');
            if (this.warningContent) this.warningContent.innerHTML = '';
        }
        if (this.inputContainer) {
            this.inputContainer.classList.add('hidden');
            if (this.input) {
                this.input.value = '';
                this.input.classList.remove('border-red-500');
            }
        }
        if (this.dynamicContent) {
            this.dynamicContent.innerHTML = '';
        }
    }
    
    _getIconSVG(iconType, iconColor) {
        const icons = {
            info: {
                blue: `<svg class="mx-auto mb-4 text-blue-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                </svg>`,
                orange: `<svg class="mx-auto mb-4 text-orange-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                </svg>`,
                red: `<svg class="mx-auto mb-4 text-red-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                </svg>`
            },
            warning: {
                blue: `<svg class="mx-auto mb-4 text-blue-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                </svg>`,
                orange: `<svg class="mx-auto mb-4 text-orange-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                </svg>`,
                red: `<svg class="mx-auto mb-4 text-red-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                </svg>`
            }
        };
        return icons[iconType]?.[iconColor] || icons.info.blue;
    }
    
    _getWarningBoxClasses(color) {
        const classes = {
            blue: 'bg-blue-50 border border-blue-300 rounded-lg p-3 mb-4',
            orange: 'bg-orange-50 border border-orange-300 rounded-lg p-3 mb-4',
            red: 'bg-yellow-50 border border-yellow-300 rounded-lg p-3 mb-4'
        };
        return classes[color] || classes.blue;
    }
    
    _getWarningTextClasses(color) {
        const classes = {
            blue: 'text-blue-800',
            orange: 'text-orange-800',
            red: 'text-yellow-800'
        };
        return classes[color] || classes.blue;
    }

    hide() {
        this.modal.classList.add('hidden');
        // Clear callbacks
        if (this.confirm) {
            this.confirm.onclick = null;
        }
        // Remove body button handler if exists
        if (this.bodyButtonHandler && this.body) {
            this.body.removeEventListener('click', this.bodyButtonHandler);
            this.bodyButtonHandler = null;
        }
        // Reset optional elements
        this._resetOptionalElements();
        // Reset modal size
        this._resetModalSize();
        // Call onClose if provided
        if (this.onCloseCallback) {
            this.onCloseCallback();
            this.onCloseCallback = null;
        }
    }
    
    _resetModalSize() {
        const modalContainer = document.querySelector('#app-modal > div');
        if (modalContainer) {
            modalContainer.className = modalContainer.className.replace(/max-w-\w+/g, 'max-w-md');
        }
    }
    
    // Helper to get confirmation input value (for validation)
    getConfirmationInputValue() {
        return this.input ? this.input.value.trim() : '';
    }
    
    // Helper to validate confirmation input
    validateConfirmationInput(requiredText) {
        if (!this.input) return true;
        const value = this.input.value.trim();
        if (value !== requiredText) {
            this.input.classList.add('border-red-500');
            this.input.focus();
            return false;
        }
        this.input.classList.remove('border-red-500');
        return true;
    }
}

// Export singleton instance
let modal = null;

// Initialize modal when DOM is ready
function initializeModal() {
    if (!modal) {
        const modalElement = document.getElementById('app-modal');
        if (modalElement) {
            modal = new Modal('app-modal');
            window.Modal = modal;
        } else {
            // Retry if element not found yet
            setTimeout(initializeModal, 50);
        }
    }
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initializeModal);
} else {
    // DOM already loaded, but element might not be in base.html yet
    setTimeout(initializeModal, 0);
}

export { Modal, modal };
