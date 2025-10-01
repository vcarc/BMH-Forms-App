class LabelManager {
    constructor(options = {}) {
        this.options = {
            cvsMemberCheckboxId: options.cvsMemberCheckboxId,
            adminCheckboxId: options.adminCheckboxId,
            cvsMemberLabelId: options.cvsMemberLabelId,
            adminLabelId: options.adminLabelId,
            cvsWarningId: options.cvsWarningId,
            adminWarningId: options.adminWarningId,
            adminNewWarningClass: options.adminNewWarningClass || '.admin-new-warning',
            adminExistingWarningClass: options.adminExistingWarningClass || '.admin-existing-warning',
            adminRemoveWarningClass: options.adminRemoveWarningClass || '.admin-remove-warning'
        };

        this.init();
    }

    init() {
        this.cvsMemberCheckbox = document.getElementById(this.options.cvsMemberCheckboxId);
        this.adminCheckbox = document.getElementById(this.options.adminCheckboxId);
        this.cvsMemberLabel = document.getElementById(this.options.cvsMemberLabelId);
        this.adminLabel = document.getElementById(this.options.adminLabelId);
        this.cvsWarning = document.getElementById(this.options.cvsWarningId);
        this.adminWarning = document.getElementById(this.options.adminWarningId);

        if (this.adminWarning) {
            this.adminNewWarning = this.adminWarning.querySelector(this.options.adminNewWarningClass);
            this.adminExistingWarning = this.adminWarning.querySelector(this.options.adminExistingWarningClass);
            this.adminRemoveWarning = this.adminWarning.querySelector(this.options.adminRemoveWarningClass);
        }

        // Set initial states based on checkbox values
        if (this.cvsMemberCheckbox) {
            this.cvsMemberCheckbox.dataset.initialState = this.cvsMemberCheckbox.checked.toString();
        }
        if (this.adminCheckbox) {
            this.adminCheckbox.dataset.initialState = this.adminCheckbox.checked.toString();
        }

        // Bind the update methods to this instance
        this.updateLabels = this.updateLabels.bind(this);
        this.updateCvsLabel = this.updateCvsLabel.bind(this);
        this.updateAdminLabel = this.updateAdminLabel.bind(this);

        this.setupEventListeners();
        this.updateLabels(); // Initial update
    }

    setupEventListeners() {
        if (this.cvsMemberCheckbox) {
            this.cvsMemberCheckbox.addEventListener('change', this.updateLabels);
        }
        
        if (this.adminCheckbox) {
            this.adminCheckbox.addEventListener('change', this.updateLabels);
        }
    }

    updateLabels() {
        this.updateCvsLabel();
        this.updateAdminLabel();
    }

    updateCvsLabel() {
        if (!this.cvsMemberCheckbox || !this.cvsMemberLabel) return;

        const span = this.cvsMemberLabel.querySelector('span');
        if (!span) return;

        if (this.cvsMemberCheckbox.checked) {
            span.classList.remove('bg-gray-100', 'text-gray-800');
            span.classList.add('bg-green-100', 'text-green-800');
        } else {
            span.classList.remove('bg-green-100', 'text-green-800');
            span.classList.add('bg-gray-100', 'text-gray-800');
        }

        // Handle warning if exists
        if (this.cvsWarning) {
            if (!this.cvsMemberCheckbox.checked && this.cvsMemberCheckbox.dataset.initialState === 'true') {
                this.cvsWarning.classList.remove('hidden');
            } else {
                this.cvsWarning.classList.add('hidden');
            }
        }
    }

    updateAdminLabel() {
        if (!this.adminCheckbox || !this.adminLabel) return;

        const span = this.adminLabel.querySelector('span');
        if (!span) return;

        if (this.adminCheckbox.checked) {
            span.classList.remove('bg-gray-100', 'text-gray-800');
            span.classList.add('bg-purple-100', 'text-purple-800');
        } else {
            span.classList.remove('bg-purple-100', 'text-purple-800');
            span.classList.add('bg-gray-100', 'text-gray-800');
        }

        // Handle warnings if they exist
        if (this.adminWarning) {
            const isInitiallyAdmin = this.adminCheckbox.dataset.initialState === 'true';

            if (this.adminCheckbox.checked) {
                this.adminWarning.classList.remove('hidden');
                if (isInitiallyAdmin) {
                    if (this.adminNewWarning) this.adminNewWarning.classList.add('hidden');
                    if (this.adminExistingWarning) this.adminExistingWarning.classList.remove('hidden');
                    if (this.adminRemoveWarning) this.adminRemoveWarning.classList.add('hidden');
                } else {
                    if (this.adminNewWarning) this.adminNewWarning.classList.remove('hidden');
                    if (this.adminExistingWarning) this.adminExistingWarning.classList.add('hidden');
                    if (this.adminRemoveWarning) this.adminRemoveWarning.classList.add('hidden');
                }
            } else {
                if (isInitiallyAdmin) {
                    this.adminWarning.classList.remove('hidden');
                    if (this.adminNewWarning) this.adminNewWarning.classList.add('hidden');
                    if (this.adminExistingWarning) this.adminExistingWarning.classList.add('hidden');
                    if (this.adminRemoveWarning) this.adminRemoveWarning.classList.remove('hidden');
                } else {
                    this.adminWarning.classList.add('hidden');
                }
            }
        }
    }
}

// Make LabelManager available globally
window.LabelManager = LabelManager;

// Export for module systems if available
if (typeof module !== 'undefined' && module.exports) {
    module.exports = LabelManager;
} 