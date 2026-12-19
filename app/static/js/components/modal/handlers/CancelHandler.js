// CancelHandler.js - Business logic for cancel operations
export function handleCancel(action, data, modal) {
    const {
        date,
        patientName,
        formIds,
        isSelfEvaluation,
        title,
        description,
        formData,
        formAction,
        onConfirm: customOnConfirm
    } = data;
    
    // Determine URL
    let cancelUrl = null;
    if (action === 'cancel-form') {
        if (isSelfEvaluation === 'true') {
            cancelUrl = window.selfEvalCancelUrl || '/paciente-zero/cancel';
        } else {
            cancelUrl = window.cancelFormUrl || '/forms_management/cancelar/0';
        }
    }
    
    // Build description if not provided
    let finalDescription = description;
    if (!finalDescription && action === 'cancel-form') {
        finalDescription = `Tem certeza que deseja cancelar o link enviado para ${patientName || ''} em ${date || ''}?`;
    } else if (!finalDescription) {
        finalDescription = 'Tem certeza que deseja cancelar este link?';
    }
    
    // For cancel-form, we need to show a form inside the modal
    if (action === 'cancel-form' && cancelUrl) {
        // Parse formIds if it's a string
        let parsedFormIds = formIds;
        if (typeof formIds === 'string') {
            parsedFormIds = formIds.split(',').map(id => id.trim()).join(',');
        }
        
        // The hidden inputs and the description carry data from the page: they are filled in below as values and text, never parsed as HTML.
        const hiddenFields = formData ? Object.entries(formData) : [['formIds', parsedFormIds || '']];
        
        const bodyHTML = `
            <div class="text-center">
                <svg class="mx-auto mb-4 text-orange-500 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                </svg>
                <p class="text-sm text-gray-600 mb-4" data-cancel-description></p>
                <div class="bg-yellow-50 border border-yellow-300 rounded-lg p-3 mb-4">
                    <div class="flex flex-col items-center text-center">
                        <div class="text-sm">
                            <p class="text-yellow-800 font-medium">Esta operação não pode ser desfeita.</p>
                            <p class="text-yellow-800 mt-1">O link será inabilitado permanentemente e não estará mais disponível para acesso pelo paciente.</p>
                        </div>
                    </div>
                </div>
                <form id="cancel-form-modal-form" method="POST" action="${cancelUrl}" class="flex justify-center sibling-space-x-3 mt-4">
                    <input type="hidden" name="csrf_token" value="${document.querySelector('meta[name="csrf-token"]').content}">
                    <button type="button" data-action="cancel" class="px-4 py-2 bg-gray-200 hover:bg-gray-300 text-gray-800 rounded-lg text-sm">
                        Voltar
                    </button>
                    <button type="submit" class="px-4 py-2 bg-orange-500 hover:bg-orange-600 text-white rounded-lg text-sm">
                        Cancelar
                    </button>
                </form>
            </div>
        `;
        
        modal.show({
            title: title || 'Cancelar Link',
            body: bodyHTML,
            hideConfirm: true,
            hideCancel: true,
            onClose: () => {
                if (customOnConfirm) {
                    customOnConfirm();
                }
            }
        });
        
        const description = document.querySelector('#app-modal [data-cancel-description]');
        if (description) description.textContent = finalDescription;
        const modalForm = document.getElementById('cancel-form-modal-form');
        if (modalForm) {
            hiddenFields.forEach(([name, value]) => {
                const input = document.createElement('input');
                input.type = 'hidden';
                input.name = name;
                input.value = value;
                modalForm.prepend(input);
            });
        }

        // Handle form submission
        setTimeout(() => {
            const form = document.getElementById('cancel-form-modal-form');
            if (form) {
                form.addEventListener('submit', (e) => {
                    if (customOnConfirm) {
                        customOnConfirm();
                    }
                    // Don't prevent default - let form submit normally
                });
                
                // Handle cancel button
                const cancelBtn = form.querySelector('[data-action="cancel"]');
                if (cancelBtn) {
                    cancelBtn.addEventListener('click', (e) => {
                        e.preventDefault();
                        modal.hide();
                    });
                }
            }
        }, 100);
    } else {
        // Simple cancel modal (no form) - using template-based pattern
        modal.show({
            title: title || 'Cancelar Link',
            description: finalDescription,
            confirmText: 'Cancelar',
            confirmClass: 'px-4 py-2 bg-orange-500 hover:bg-orange-600 text-white rounded-lg text-sm',
            cancelText: 'Voltar',
            iconType: 'warning',
            iconColor: 'orange',
            warningText: `
                <svg class="w-5 h-5 text-orange-500 mb-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                </svg>
                <p class="text-orange-800 font-medium">Atenção</p>
                <p class="text-orange-800 mt-1">O link será inabilitado permanentemente e não estará mais disponível para acesso pelo paciente.</p>
            `,
            warningColor: 'orange',
            onConfirm: () => {
                if (customOnConfirm) {
                    customOnConfirm();
                }
                return true;
            }
        });
    }
}

// Direct function call support (for backward compatibility)
export async function showCancelModal(config = {}) {
    const { modal } = await import('../Modal.js');
    handleCancel('cancel', {
        title: config.title,
        description: config.description,
        onConfirm: config.onConfirm
    }, modal);
}

export async function showCancelFormModal(config = {}) {
    const { modal } = await import('../Modal.js');
    handleCancel('cancel-form', {
        title: config.title,
        description: config.description,
        formData: config.formData,
        formAction: config.formAction,
        onConfirm: config.onConfirm
    }, modal);
}



