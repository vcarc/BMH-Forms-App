// ===========================================
// DEBUG CONFIGURATION
// ===========================================
const MODAL_DEBUG_MODE = true; // Set to false to disable all debug logging

// Debug utility function for Modal
const modalDebug = {
    log: (...args) => {
        if (MODAL_DEBUG_MODE) {
            // console.log('[MODAL DEBUG]', ...args);
        }
    },
    error: (...args) => {
        if (MODAL_DEBUG_MODE) {
            console.error('[MODAL DEBUG ERROR]', ...args);
        }
    },
    warn: (...args) => {
        if (MODAL_DEBUG_MODE) {
            console.warn('[MODAL DEBUG WARN]', ...args);
        }
    },
    info: (...args) => {
        if (MODAL_DEBUG_MODE) {
            console.info('[MODAL DEBUG INFO]', ...args);
        }
    }
};

class Modal {
    constructor(options = {}) {
        this.id = options.id;
        this.onClose = options.onClose || (() => {});
        this.onConfirm = options.onConfirm;
        this.onShow = options.onShow || (() => {});
        this.backdrop = options.backdrop !== false;
        
        // Enhanced confirmation options
        this.requireConfirmText = options.requireConfirmText || null; // e.g., "CONFIRMAR"
        this.confirmationInputId = options.confirmationInputId || null;
        this.onConfirmationFail = options.onConfirmationFail || (() => {});
        
        // Custom validation function
        this.customValidation = options.customValidation || null; // Custom validation before confirm
        
        this.modal = document.getElementById(this.id);
        this.closeButtons = this.modal.querySelectorAll('[data-modal-close]');
        this.confirmButton = this.modal.querySelector('[data-modal-confirm]');
        this.cancelButton = this.modal.querySelector('[data-modal-cancel]');
        this.confirmationInput = this.confirmationInputId ? 
            document.getElementById(this.confirmationInputId) : null;
        
        this.setupEventListeners();
    }

    setupEventListeners() {
        // Close button handlers
        this.closeButtons.forEach(button => {
            button.addEventListener('click', () => this.hide());
        });

        // Confirm button handler with enhanced validation
        if (this.confirmButton && this.onConfirm) {
            this.confirmButton.addEventListener('click', () => {
                // Check type-to-confirm validation if required
                if (this.requireConfirmText && this.confirmationInput) {
                    const inputValue = this.confirmationInput.value.trim();
                    if (inputValue !== this.requireConfirmText) {
                        this.onConfirmationFail();
                        return; // Don't proceed with confirmation
                    }
                }
                
                // Run custom validation if provided
                if (this.customValidation) {
                    const validationResult = this.customValidation();
                    if (validationResult === false) {
                        return; // Don't proceed if validation fails
                    }
                }
                
                // Proceed with confirmation
                const result = this.onConfirm();
                
                // Only auto-hide if onConfirm doesn't return false
                if (result !== false) {
                    this.hide();
                }
            });
        }

        // Cancel button handler
        if (this.cancelButton) {
            this.cancelButton.addEventListener('click', () => this.hide());
        }

        // Backdrop click handler
        if (this.backdrop) {
            this.modal.addEventListener('click', (event) => {
                if (event.target === this.modal) {
                    this.hide();
                }
            });
        }
    }

    show() {
        this.modal.classList.remove('hidden');
        this.modal.classList.add('flex');
        
        // Enhanced auto-focus and input management
        if (this.confirmationInput) {
            this.confirmationInput.value = '';
            setTimeout(() => this.confirmationInput.focus(), 100);
        }
        
        this.onShow();
        return this;
    }

    hide() {
        this.modal.classList.remove('flex');
        this.modal.classList.add('hidden');
        this.onClose();
        return this;
    }

    setContent(content) {
        const contentContainer = this.modal.querySelector('[data-modal-content]');
        if (contentContainer) {
            contentContainer.innerHTML = content;
        }
        return this;
    }

    updateConfirmButton(options = {}) {
        if (this.confirmButton) {
            if (options.text) this.confirmButton.textContent = options.text;
            if (options.classes) {
                this.confirmButton.className = options.classes;
            }
        }
        return this;
    }

    // Enhanced content setting with specific element targeting
    setDescription(description, elementId = null) {
        const target = elementId ? 
            document.getElementById(elementId) : 
            this.modal.querySelector('p[id*="description"], .description');
        
        if (target) {
            target.textContent = description;
        }
        return this;
    }

    // Update confirmation requirements dynamically
    setConfirmationRequirements(options = {}) {
        if (options.requireConfirmText !== undefined) {
            this.requireConfirmText = options.requireConfirmText;
        }
        if (options.confirmationInputId) {
            this.confirmationInputId = options.confirmationInputId;
            this.confirmationInput = document.getElementById(options.confirmationInputId);
        }
        if (options.onConfirmationFail) {
            this.onConfirmationFail = options.onConfirmationFail;
        }
        return this;
    }

    // Set dynamic content in named elements
    setElementContent(elementId, content) {
        const element = document.getElementById(elementId);
        if (element) {
            element.textContent = content;
        }
        return this;
    }

    static init(modalId, options = {}) {
        return new Modal({ id: modalId, ...options });
    }

    // Convenience method for delete confirmations
    static initDeleteModal(modalId, options = {}) {
        const defaults = {
            requireConfirmText: options.requireTypeConfirm ? 'CONFIRMAR' : null,
            confirmationInputId: options.requireTypeConfirm ? 
                modalId.replace('-modal', '-confirmation') : null,
            onConfirmationFail: options.onConfirmationFail || (() => {
                if (window.FlashMessages) {
                    window.FlashMessages.addFlashMessage(
                        'Digite "CONFIRMAR" para proceder com a exclusão.', 
                        'error'
                    );
                }
            })
        };
        
        return new Modal({ 
            id: modalId, 
            ...defaults,
            ...options 
        });
    }

    // Convenience method for form modals with validation
    static initFormModal(modalId, options = {}) {
        const defaults = {
            onConfirm: options.onConfirm || (() => {
                // Default: submit the form inside the modal
                const form = document.querySelector(`#${modalId} form`);
                if (form) {
                    form.submit();
                    return false; // Prevent auto-hide since form submission handles it
                }
            })
        };
        
        // Handle onClose separately to avoid overwriting
        let finalOnClose;
        if (options.clearFormOnClose) {
            finalOnClose = () => {
                // Generic form clearing functionality
                Modal.clearModalForm(modalId);
                if (options.onClose) {
                    options.onClose();
                }
            };
        } else {
            finalOnClose = options.onClose;
        }
        
        return new Modal({ 
            id: modalId, 
            ...defaults,
            ...options,
            onClose: finalOnClose 
        });
    }

    // Clear form within a modal
    static clearModalForm(modalId) {
        const modal = document.getElementById(modalId);
        if (!modal) return;
        
        const form = modal.querySelector('form');
        if (!form) return;
        
        // Reset the form
        form.reset();
        
        // Clear validation errors
        const errorElements = form.querySelectorAll('.border-red-500, .border-red-300');
        errorElements.forEach(element => {
            element.classList.remove('border-red-500', 'border-red-300');
        });
        
        // Clear any error messages
        const errorMessages = form.querySelectorAll('.text-red-500, .text-red-600');
        errorMessages.forEach(element => {
            element.textContent = '';
        });
    }

    // Global event delegation for modals
    static initEventDelegation() {
        document.addEventListener('click', (event) => {
            const trigger = event.target.closest('[data-modal-trigger]');
            if (trigger) {
                event.preventDefault();
                Modal.handleTrigger(trigger);
            }
        });
    }

    static handleTrigger(trigger) {
        if (trigger.dataset.modalType) {
            const modalType = trigger.dataset.modalType;
            
            if (modalType === 'delete') {
                Modal.handleDelete(trigger);
            } else if (modalType === 'cancel') {
                Modal.handleCancel(trigger);
            }
        } else if (trigger.dataset.modalClose) {
            Modal.handleClose(trigger);
        }
    }

    // Handle close buttons with data-modal-close
    static handleClose(trigger) {
        const modalId = trigger.dataset.modalClose;
        const modal = document.getElementById(modalId);
        if (modal) {
            modal.classList.remove('flex');
            modal.classList.add('hidden');
        }
    }

    // Utility methods for handling data attributes
    static handleDelete(trigger) {
        const deleteId = trigger.dataset.deleteId;
        const patientName = trigger.dataset.patientName;
        const formName = trigger.dataset.formName;
        const formIds = trigger.dataset.formIds;
        
        // Call the global function that was previously inline
        if (window.showDeleteModal) {
            if (formIds) {
                // Handle batch delete with form IDs
                // Fix: formIds is a comma-separated string, not JSON
                const parsedFormIds = formIds.split(',').map(id => parseInt(id.trim()));
                window.showDeleteModal(deleteId, patientName, formName, parsedFormIds);
            } else {
                // Handle single delete
                window.showDeleteModal(deleteId, patientName, formName);
            }
        }
    }

    static handleCancel(trigger) {
        const date = trigger.dataset.date;
        const patientName = trigger.dataset.patientName;
        const formIds = trigger.dataset.formIds;
        
        // Call the global function that was previously inline
        if (window.showCancelLinkModal) {
            // Fix: formIds is a comma-separated string, not JSON
            const parsedFormIds = formIds.split(',').map(id => parseInt(id.trim()));
            window.showCancelLinkModal(date, patientName, parsedFormIds);
        }
    }
}

// Make Modal available globally
window.Modal = Modal;

// Export for module systems if available
if (typeof module !== 'undefined' && module.exports) {
    module.exports = Modal;
}

        modalDebug.log('Base modal functionality loaded'); 