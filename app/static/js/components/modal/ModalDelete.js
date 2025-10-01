// ModalDelete.js - Delete modal functionality
// Extends the base Modal class with dynamic delete modal generation

import { Modal } from './Modal.js';

// Wait for Modal to be available globally
document.addEventListener('DOMContentLoaded', () => {
    // Ensure Modal is available globally
    if (window.Modal) {
        console.log('ModalDelete: Modal class available, adding methods');
        
        // Add delete modal functionality to Modal class
        Modal.showDeleteModal = function(config = {}) {
    const {
        title = 'Excluir Item',
        description = 'Tem certeza que deseja excluir este item?',
        extraWarning = '',
        onConfirm = () => {},
        onCancel = () => {}
    } = config;

    // Create modal HTML dynamically
    const modalId = 'dynamic-delete-modal';
    const confirmInputId = 'dynamic-delete-confirmation';
    
    // Remove existing modal if any
    const existingModal = document.getElementById(modalId);
    if (existingModal) {
        existingModal.remove();
    }

    // Create modal HTML
    const modalHTML = `
        <div id="${modalId}" class="fixed inset-0 bg-gray-500 bg-opacity-75 flex items-center justify-center z-50">
            <div class="bg-white rounded-lg shadow-xl max-w-md w-full mx-2 p-6">
                <div class="flex justify-between items-center mb-4">
                    <h3 class="text-lg font-medium text-gray-900">${title}</h3>
                    <button type="button" class="text-gray-400 hover:text-gray-500" data-action="cancel">
                        <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                        </svg>
                    </button>
                </div>
                
                <div class="text-center">
                    <svg class="mx-auto mb-4 text-red-600 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                    </svg>
                    
                    <p class="text-sm text-gray-600 mb-4">${description}</p>
                    
                    <div class="bg-yellow-50 border border-yellow-300 rounded-lg p-3 mb-4">
                        <div class="flex flex-col items-center text-center">
                            
                            <div class="text-sm">
                                <p class="text-yellow-800 font-medium">Esta operação não pode ser desfeita.</p>
                                <p class="text-yellow-800 mt-1">Uma vez excluídos, esses resultados não poderão ser recuperados.</p>
                            </div>
                        </div>
                    </div>
                    
                    <p class="text-xs text-gray-600 mb-3">
                        Digite <strong>CONFIRMAR</strong> para proceder:
                    </p>
                    <input type="text" id="${confirmInputId}" 
                           class="w-full px-3 py-2 border border-gray-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-red-500 focus:border-red-500 mb-4" 
                           placeholder="Digite CONFIRMAR">
                </div>
                
                <div class="flex justify-center space-x-3 mt-4">
                    <button data-action="cancel" class="px-4 py-2 bg-gray-200 hover:bg-gray-300 text-gray-800 rounded-lg text-sm">
                        Cancelar
                    </button>
                    <button data-action="confirm" class="px-4 py-2 bg-red-600 hover:bg-red-700 text-white rounded-lg text-sm">
                        Confirmar Exclusão
                    </button>
                </div>
            </div>
        </div>
    `;

    // Add modal to DOM
    document.body.insertAdjacentHTML('beforeend', modalHTML);
    const modal = document.getElementById(modalId);

    // Handle confirmation
    const handleConfirm = () => {
        console.log('ModalDelete: handleConfirm called');
        const input = document.getElementById(confirmInputId);
        const inputValue = input.value.trim();
        console.log('ModalDelete: Input value:', inputValue);
        
        if (inputValue !== 'CONFIRMAR') {
            console.log('ModalDelete: Confirmation text incorrect, highlighting input');
            input.classList.add('border-red-500');
            input.focus();
            return;
        }
        
        console.log('ModalDelete: Confirmation validated, calling onConfirm');
        onConfirm();
        document.removeEventListener('keydown', keyHandler);
        modal.remove();
    };

    const handleCancel = () => {
        console.log('ModalDelete: handleCancel called');
        onCancel();
        document.removeEventListener('keydown', keyHandler);
        modal.remove();
    };

    // Add event listeners with proper event delegation
    modal.addEventListener('click', (e) => {
        console.log('ModalDelete: Modal click detected:', e.target);
        
        // Check if clicked element or closest parent has data-action
        const actionElement = e.target.closest('[data-action]');
        console.log('ModalDelete: Action element found:', actionElement);
        
        if (actionElement) {
            const action = actionElement.dataset.action;
            console.log('ModalDelete: Action:', action);
            
            if (action === 'confirm') {
                console.log('ModalDelete: Confirm button clicked');
                handleConfirm();
            } else if (action === 'cancel') {
                console.log('ModalDelete: Cancel button clicked');
                handleCancel();
            }
        } else {
            // Backdrop click to close - DISABLED to prevent accidental closing
            // console.log('ModalDelete: Backdrop clicked');
            // handleCancel();
            console.log('ModalDelete: No action element found, target:', e.target);
        }
    });

    // Add direct event listeners to buttons as backup
    const cancelButtons = modal.querySelectorAll('[data-action="cancel"]');
    const confirmButtons = modal.querySelectorAll('[data-action="confirm"]');
    
    cancelButtons.forEach(button => {
        button.addEventListener('click', (e) => {
            console.log('ModalDelete: Direct cancel button listener triggered');
            e.preventDefault();
            e.stopPropagation();
            handleCancel();
        });
    });
    
    confirmButtons.forEach(button => {
        button.addEventListener('click', (e) => {
            console.log('ModalDelete: Direct confirm button listener triggered');
            e.preventDefault();
            e.stopPropagation();
            handleConfirm();
        });
    });

    // Add keyboard event listeners
    const keyHandler = (e) => {
        if (e.key === 'Escape') {
            console.log('ModalDelete: Escape key pressed, canceling');
            e.preventDefault();
            e.stopPropagation();
            handleCancel();
        } else if (e.key === 'Enter') {
            console.log('ModalDelete: Enter key pressed, confirming');
            e.preventDefault();
            e.stopPropagation();
            handleConfirm();
        }
    };
    
    document.addEventListener('keydown', keyHandler);
    
    // Auto-focus confirmation input
    setTimeout(() => {
        document.getElementById(confirmInputId)?.focus();
    }, 100);

    return { 
        hide: () => {
            document.removeEventListener('keydown', keyHandler);
            modal.remove();
        }
    };
}

        console.log('ModalDelete: Delete modal functionality loaded');
        console.log('ModalDelete: Modal.showDeleteModal exists:', !!Modal.showDeleteModal);
    } else {
        console.error('ModalDelete: Modal class not available');
    }
}); 