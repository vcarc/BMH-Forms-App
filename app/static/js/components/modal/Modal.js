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

        // Backdrop click handler - DISABLED to prevent accidental closing
        // if (this.backdrop) {
        //     this.modal.addEventListener('click', (event) => {
        //         if (event.target === this.modal) {
        //             this.hide();
        //         }
        //     });
        // }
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
        // // console.log('Modal: Initializing event delegation');
        // // console.log('Modal: Modal class exists:', !!Modal);
        // // console.log('Modal: Modal methods available:', Object.getOwnPropertyNames(Modal));
        document.addEventListener('click', (event) => {
            const trigger = event.target.closest('[data-modal-trigger]');
            if (trigger) {
                // console.log('Modal: Trigger found:', trigger.dataset.modalType);
                // console.log('Modal: Trigger element:', trigger);
                event.preventDefault();
                Modal.handleTrigger(trigger);
            }
            
            // Handle close buttons separately
            const closeButton = event.target.closest('[data-modal-close]');
            if (closeButton) {
                event.preventDefault();
                Modal.handleClose(closeButton);
            }
        });
        // console.log('Modal: Event delegation initialized successfully');
    }

    static handleTrigger(trigger) {
        // console.log('Modal: handleTrigger called with modalType:', trigger.dataset.modalType);
        // console.log('Modal: trigger element:', trigger);
        // console.log('Modal: trigger dataset:', trigger.dataset);
        if (trigger.dataset.modalType) {
            const modalType = trigger.dataset.modalType;
            
            if (modalType === 'delete') {
                // console.log('Modal: Handling delete');
                Modal.handleDelete(trigger);
            } else if (modalType === 'delete-single') {
                // console.log('Modal: Handling delete-single');
                Modal.handleDeleteSingle(trigger);
            } else if (modalType === 'delete-batch') {
                // console.log('Modal: Handling delete-batch');
                Modal.handleDeleteBatch(trigger);
            } else if (modalType === 'cancel') {
                // console.log('Modal: Handling cancel');
                Modal.handleCancel(trigger);
            } else if (modalType === 'cancel-form') {
                // console.log('Modal: Handling cancel-form');
                Modal.handleCancelForm(trigger);
            } else {
                console.warn('Modal: Unknown modal type:', modalType);
            }
        } else {
            console.warn('Modal: No modal type found in trigger dataset');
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

    static handleDeleteSingle(trigger) {
        // console.log('Modal: handleDeleteSingle called');
        const deleteId = trigger.dataset.deleteId;
        const patientName = trigger.dataset.patientName;
        const formName = trigger.dataset.formName;
        const isSelfEvaluation = trigger.dataset.isSelfEvaluation === 'true';
        
        // Determine the correct URL based on whether it's self-evaluation or patient form
        const deleteUrl = isSelfEvaluation
            ? (window.selfEvalDeleteUrl || '/paciente-zero/delete')
            : window.deleteResultUrl.replace('SHORT_ID_PLACEHOLDER', deleteId);
        
        // console.log('Modal: deleteId:', deleteId, 'patientName:', patientName, 'formName:', formName);
        // console.log('Modal: Modal.showDeleteModal exists:', !!Modal.showDeleteModal);
        
        // Use the new ModalDelete.showDeleteModal for single deletion
        if (Modal.showDeleteModal) {
            Modal.showDeleteModal({
                title: 'Excluir Resultado',
                description: `Excluir os resultados de ${patientName} referentes ao formulário ${formName}?`,
                onConfirm: () => {
                    // Create and submit form
                    const form = document.createElement('form');
                    form.method = 'POST';
                    form.action = deleteUrl;
                    
                    // For self-evaluation, we need to pass short_id
                    if (isSelfEvaluation) {
                        const shortIdInput = document.createElement('input');
                        shortIdInput.type = 'hidden';
                        shortIdInput.name = 'short_id';
                        shortIdInput.value = deleteId;
                        form.appendChild(shortIdInput);
                    }
                    
                    document.body.appendChild(form);
                    form.submit();
                }
            });
        } else {
            console.error('Modal: Modal.showDeleteModal is not available');
        }
    }

    static handleDeleteBatch(trigger) {
        const deleteId = trigger.dataset.deleteId;
        const patientName = trigger.dataset.patientName;
        const formName = trigger.dataset.formName;
        const formIds = trigger.dataset.formIds;
        const isSelfEvaluation = trigger.dataset.isSelfEvaluation === 'true';
        
        // Determine the correct URL based on whether it's self-evaluation or patient form
        const deleteUrl = isSelfEvaluation
            ? (window.selfEvalDeleteUrl || '/paciente-zero/delete')
            : window.deleteResultUrl.replace('SHORT_ID_PLACEHOLDER', deleteId);
        
        // Use the new ModalDelete.showDeleteModal for batch deletion
        if (Modal.showDeleteModal) {
            // Fix: formIds is a comma-separated string, not JSON
            const parsedFormIds = formIds.split(',').map(id => parseInt(id.trim()));
            const date = formName.replace('Avaliações canceladas de ', '').replace('Formulários cancelados de ', '');
            
            Modal.showDeleteModal({
                title: 'Excluir Formulários Cancelados',
                description: `Excluir os formulários cancelados de ${patientName} do dia ${date}?`,
                extraWarning: 'Eles serão excluídos automaticamente em 48h.',
                onConfirm: () => {
                    // Create and submit form with form IDs
                    const form = document.createElement('form');
                    form.method = 'POST';
                    form.action = deleteUrl;
                    
                    const formIdsInput = document.createElement('input');
                    formIdsInput.type = 'hidden';
                    formIdsInput.name = 'formIds';
                    formIdsInput.value = formIds;
                    form.appendChild(formIdsInput);
                    
                    document.body.appendChild(form);
                    form.submit();
                }
            });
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

    static handleCancelForm(trigger) {
        // console.log('Modal: handleCancelForm called');
        // console.log('Modal: trigger element:', trigger);
        // console.log('Modal: trigger dataset:', trigger.dataset);
        const date = trigger.dataset.date;
        const patientName = trigger.dataset.patientName;
        const formIds = trigger.dataset.formIds;
        const isSelfEvaluation = trigger.dataset.isSelfEvaluation === 'true';
        
        // Determine the correct URL based on whether it's self-evaluation or patient form
        const cancelUrl = isSelfEvaluation 
            ? (window.selfEvalCancelUrl || '/paciente-zero/cancel')
            : (window.cancelFormUrl || '/forms_management/cancelar/0');
        
        // console.log('Modal: date:', date, 'patientName:', patientName, 'formIds:', formIds);
        // console.log('Modal: Modal.showCancelFormModal exists:', !!Modal.showCancelFormModal);
        // console.log('Modal: cancelUrl:', cancelUrl);
        
        // Use the new ModalCancel.showCancelFormModal
        if (Modal.showCancelFormModal) {
            // console.log('Modal: About to call Modal.showCancelFormModal');
            // Fix: formIds is a comma-separated string, not JSON
            const parsedFormIds = formIds.split(',').map(id => parseInt(id.trim()));
            // console.log('Modal: parsedFormIds:', parsedFormIds);
            Modal.showCancelFormModal({
                title: 'Cancelar Link',
                description: `Tem certeza que deseja cancelar o link enviado para ${patientName} em ${date}?`,
                formData: { formIds: formIds },
                formAction: cancelUrl
            });
            // console.log('Modal: Modal.showCancelFormModal called successfully');
        } else {
            console.error('Modal: Modal.showCancelFormModal is not available');
            console.error('Modal: Available Modal methods:', Object.getOwnPropertyNames(Modal));
        }
    }
}

// Make Modal available globally (for backward compatibility)
window.Modal = Modal;

// ES6 module export
export { Modal };
