// FormHandler.js - Business logic for form modals
export function handleForm(action, data, modal) {
    const {
        title = 'Form Modal',
        fields = [],
        submitText = 'Salvar',
        onSubmit,
        onCancel,
        maxWidth = 'max-w-xl'
    } = data;
    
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
                            class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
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
                           class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]"
                           placeholder="${label}">
                </div>
            `;
        }
    }).join('');
    
    // Build body HTML with form
    const bodyHTML = `
        <form id="form-modal-form" class="sibling-space-y-4">
            ${fieldsHTML}
        </form>
    `;
    
    // Update modal container max-width if needed
    const modalContainer = document.querySelector('#app-modal > div');
    if (modalContainer && maxWidth !== 'max-w-md') {
        modalContainer.className = modalContainer.className.replace('max-w-md', maxWidth);
    }
    
    modal.show({
        title: title,
        body: bodyHTML,
        confirmText: submitText,
        confirmClass: 'px-4 py-2 bg-[#eee651] hover:bg-[#e8da2d] text-[#333333] rounded-lg text-sm font-medium',
        onConfirm: () => {
            const form = document.getElementById('form-modal-form');
            if (!form) return false;
            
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
                    data[field.name] = checkbox ? checkbox.checked : false;
                }
            });
            
            if (onSubmit) {
                onSubmit(data);
            }
            
            // Reset modal container max-width
            if (modalContainer) {
                modalContainer.className = modalContainer.className.replace(maxWidth, 'max-w-md');
            }
            
            return true;
        },
        onClose: () => {
            if (onCancel) {
                onCancel();
            }
            // Reset modal container max-width
            if (modalContainer) {
                modalContainer.className = modalContainer.className.replace(maxWidth, 'max-w-md');
            }
        }
    });
    
    // Auto-focus first input
    setTimeout(() => {
        const firstInput = document.querySelector('#form-modal-form input, #form-modal-form select, #form-modal-form textarea');
        if (firstInput) {
            firstInput.focus();
        }
    }, 100);
}

// Direct function call support (for backward compatibility)
export async function showFormModal(config = {}) {
    const { modal } = await import('../Modal.js');
    handleForm('form', config, modal);
}



