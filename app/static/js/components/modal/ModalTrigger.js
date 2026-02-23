// ModalTrigger.js - Event delegation for modal actions
// Routes [data-action] clicks to appropriate handlers

import { handleDelete } from './handlers/DeleteHandler.js';
import { handleCancel } from './handlers/CancelHandler.js';
import { handleForm } from './handlers/FormHandler.js';
import { handleMember } from './handlers/MemberHandler.js';

// Helper to get modal instance (waits for it to be available)
function getModal() {
    return window.Modal || null;
}

// Set up event delegation
document.addEventListener('click', (e) => {
    const trigger = e.target.closest('[data-action]');
    if (!trigger) return;
    
    e.preventDefault();
    const action = trigger.dataset.action;
    const data = { ...trigger.dataset }; // All data-* attributes
    
    const modal = getModal();
    if (!modal) {
        (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('ModalTrigger: Modal not available yet');
        return;
    }
    
    switch (action) {
        case 'delete':
        case 'delete-single':
        case 'delete-batch':
            handleDelete(action, data, modal);
            break;
        case 'cancel':
        case 'cancel-form':
            handleCancel(action, data, modal);
            break;
        case 'form':
            handleForm(action, data, modal);
            break;
        case 'member':
        case 'member-add':
        case 'member-edit':
            handleMember(action, data, modal);
            break;
        case 'unblock':
            // Standard confirmation modal for unblock action
            const email = data.email || '';
            const formId = data.formId || '';
            modal.show({
                title: 'Desbloquear Usuário',
                description: `Tem certeza que deseja desbloquear ${email}?`,
                confirmText: 'Desbloquear',
                confirmClass: 'px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white rounded-lg text-sm',
                iconColor: 'blue',
                iconType: 'info',
                warningText: 'O usuário poderá acessar o sistema novamente após o desbloqueio.',
                warningColor: 'blue',
                onConfirm: () => {
                    if (formId) {
                        const form = document.getElementById(formId);
                        if (form) {
                            form.submit();
                        }
                    }
                    return true;
                }
            });
            break;
    }
});



