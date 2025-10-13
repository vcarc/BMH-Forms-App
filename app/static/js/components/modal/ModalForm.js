// ModalForm.js - Form modal functionality
// Extends the base Modal class with dynamic form modal generation

import { Modal } from './Modal.js';

// Add form modal functionality to Modal class
Modal.showFormModal = function(config = {}) {
    const {
        title = 'Form Modal',
        fields = [],
        submitText = 'Salvar',
        onSubmit = () => {},
        onCancel = () => {},
        maxWidth = 'max-w-xl'
    } = config;

    // Create modal HTML dynamically
    const modalId = 'dynamic-form-modal';
    
    // Remove existing modal if any
    const existingModal = document.getElementById(modalId);
    if (existingModal) {
        existingModal.remove();
    }

    // Generate form fields HTML
    const fieldsHTML = fields.map(field => {
        const { name, label, type = 'text', value = '', required = false, options = [] } = field;
        
        if (type === 'hidden') {
            return `<input type="hidden" id="${name}" name="${name}" value="${value}">`;
        } else if (type === 'select') {
            const optionsHTML = options.map(opt => 
                `<option value="${opt.value}" ${opt.value === value ? 'selected' : ''}>${opt.label}</option>`
            ).join('');
            
            return `
                <div class="mb-4">
                    <label for="${name}" class="block text-sm font-medium text-gray-700 mb-2">${label}</label>
                    <select id="${name}" name="${name}" ${required ? 'required' : ''}
                            class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
                        ${optionsHTML}
                    </select>
                </div>
            `;
        } else if (type === 'checkbox') {
            return `
                <div class="mb-4">
                    <label class="flex items-center">
                        <input type="checkbox" id="${name}" name="${name}" ${value ? 'checked' : ''}
                               class="rounded border-gray-300 text-[#eee651] focus:ring-[#eee651]">
                        <span class="ml-2 text-sm text-gray-700">${label}</span>
                    </label>
                </div>
            `;
        } else {
            return `
                <div class="mb-4">
                    <label for="${name}" class="block text-sm font-medium text-gray-700 mb-2">${label}</label>
                    <input type="${type}" id="${name}" name="${name}" value="${value}" ${required ? 'required' : ''}
                           class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]"
                           placeholder="${label}">
                </div>
            `;
        }
    }).join('');

    // Create modal HTML
    const modalHTML = `
        <div id="${modalId}" class="fixed inset-0 bg-gray-500 bg-opacity-75 flex items-center justify-center z-50">
            <div class="bg-white rounded-lg ${maxWidth} w-full mx-2 sm:mx-4 max-h-[95vh] overflow-hidden">
                <div class="flex justify-between items-center p-4 sm:p-6 border-b border-gray-200">
                    <h3 class="text-lg font-medium text-gray-900">${title}</h3>
                    <button type="button" class="text-gray-400 hover:text-gray-500" data-action="cancel">
                        <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                        </svg>
                    </button>
                </div>
                
                <form id="dynamic-form" class="p-4 sm:p-6 overflow-y-auto max-h-[calc(95vh-140px)]">
                    ${fieldsHTML}
                    
                    <div class="flex flex-col space-y-2 sm:flex-row sm:justify-end sm:space-y-0 sm:space-x-3 mt-6">
                        <button type="button" data-action="cancel" class="w-full sm:w-auto px-4 py-2 bg-gray-200 hover:bg-gray-300 text-gray-800 rounded-lg text-sm">
                            Cancelar
                        </button>
                        <button type="submit" data-action="submit" class="w-full sm:w-auto px-4 py-2 bg-[#eee651] hover:bg-[#e8da2d] text-[#333333] rounded-lg text-sm font-medium">
                            ${submitText}
                        </button>
                    </div>
                </form>
            </div>
        </div>
    `;

    // Add modal to DOM
    document.body.insertAdjacentHTML('beforeend', modalHTML);
    const modal = document.getElementById(modalId);
    const form = document.getElementById('dynamic-form');

    // Handle form submission
    const handleSubmit = (e) => {
        e.preventDefault();
        
        // console.log('ModalForm: Form submission started');
        
        // Collect form data
        const formData = new FormData(form);
        const data = {};
        for (let [key, value] of formData.entries()) {
            data[key] = value;
        }
        
        // Add checkbox values (FormData doesn't include unchecked checkboxes)
        fields.forEach(field => {
            if (field.type === 'checkbox') {
                const checkbox = document.getElementById(field.name);
                data[field.name] = checkbox.checked;
            }
        });
        
        // console.log('ModalForm: Form submitted with data:', data);
        onSubmit(data);
        modal.remove();
    };

    const handleCancel = () => {
        // console.log('ModalForm: Form cancelled');
        onCancel();
        modal.remove();
    };

    // Add event listeners
    form.addEventListener('submit', handleSubmit);
    
    modal.addEventListener('click', (e) => {
        const actionElement = e.target.closest('[data-action]');
        
        if (actionElement) {
            const action = actionElement.dataset.action;
            if (action === 'cancel') {
                // console.log('ModalForm: Cancel button clicked');
                e.preventDefault();
                e.stopPropagation();
                handleCancel();
            } else if (action === 'submit') {
                // Let form submission handle this
                // console.log('ModalForm: Submit button clicked - form will handle');
            }
        } else if (e.target === modal) {
            // Backdrop click to close - DISABLED to prevent accidental closing
            // // console.log('ModalForm: Backdrop clicked');
            // handleCancel();
        }
    });

    // Keyboard support
    const keyHandler = (e) => {
        if (e.key === 'Escape') {
            // console.log('ModalForm: Escape key pressed');
            e.preventDefault();
            e.stopPropagation();
            handleCancel();
        }
    };
    
    document.addEventListener('keydown', keyHandler);
    
    // Auto-focus first input
    setTimeout(() => {
        const firstInput = modal.querySelector('input, select, textarea');
        if (firstInput) {
            firstInput.focus();
        }
    }, 100);

    return { 
        hide: () => {
            document.removeEventListener('keydown', keyHandler);
            modal.remove();
        }
    };
};

// console.log('ModalForm: Form modal functionality loaded'); 