class Modal {
    constructor(options = {}) {
        this.id = options.id;
        this.onClose = options.onClose || (() => {});
        this.onConfirm = options.onConfirm;
        this.onShow = options.onShow || (() => {});
        this.backdrop = options.backdrop !== false;
        this.modal = document.getElementById(this.id);
        this.closeButtons = this.modal.querySelectorAll('[data-modal-close]');
        this.confirmButton = this.modal.querySelector('[data-modal-confirm]');
        this.cancelButton = this.modal.querySelector('[data-modal-cancel]');
        
        this.setupEventListeners();
    }

    setupEventListeners() {
        // Close button handlers
        this.closeButtons.forEach(button => {
            button.addEventListener('click', () => this.hide());
        });

        // Confirm button handler
        if (this.confirmButton && this.onConfirm) {
            this.confirmButton.addEventListener('click', () => {
                this.onConfirm();
                this.hide();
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

    static init(modalId, options = {}) {
        return new Modal({ id: modalId, ...options });
    }
}

export default Modal; 