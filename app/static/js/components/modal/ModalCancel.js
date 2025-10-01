// ModalCancel.js - Cancel modal functionality
// Extends the base Modal class with dynamic cancel modal generation

import { Modal } from './Modal.js';

// Wait for Modal to be available globally
document.addEventListener('DOMContentLoaded', () => {
    // Ensure Modal is available globally
    if (window.Modal) {
        console.log('ModalCancel: Modal class available, adding methods');
        
        // Add cancel modal functionality to Modal class
        Modal.showCancelModal = function(config = {}) {
            const {
                title = 'Cancelar Link',
                description = 'Tem certeza que deseja cancelar este link?',
                extraWarning = '',
                onConfirm = () => {},
                onCancel = () => {}
            } = config;

            // Create modal HTML dynamically
            const modalId = 'dynamic-cancel-modal';
            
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
                            <svg class="mx-auto mb-4 text-orange-500 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                            </svg>
                            
                            <p class="text-sm text-gray-600 mb-4">${description}</p>
                            
                            <div class="bg-orange-50 border border-orange-300 rounded-lg p-3 mb-4">
                                <div class="flex flex-col items-center text-center">
                                    <svg class="w-5 h-5 text-orange-500 mb-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                                    </svg>
                                    <div class="text-sm">
                                        <p class="text-orange-800 font-medium">Atenção</p>
                                        <p class="text-orange-800 mt-1">O link será inabilitado permanentemente e não estará mais disponível para acesso pelo paciente.</p>
                                        ${extraWarning ? `<p class="text-orange-800 mt-1">${extraWarning}</p>` : ''}
                                    </div>
                                </div>
                            </div>
                        </div>
                        
                        <div class="flex justify-center space-x-3 mt-4">
                            <button data-action="cancel" class="px-4 py-2 bg-gray-200 hover:bg-gray-300 text-gray-800 rounded-lg text-sm">
                                Voltar
                            </button>
                            <button data-action="confirm" class="px-4 py-2 bg-orange-500 hover:bg-orange-600 text-white rounded-lg text-sm">
                                Cancelar
                            </button>
                        </div>
                    </div>
                </div>
            `;

            // Add modal to DOM
            document.body.insertAdjacentHTML('beforeend', modalHTML);
            const modal = document.getElementById(modalId);
            console.log('ModalCancel: Modal added to DOM with ID:', modalId);
            console.log('ModalCancel: Modal element found:', !!modal);

            // Handle confirmation
            const handleConfirm = () => {
                console.log('ModalCancel: handleConfirm called');
                onConfirm();
                document.removeEventListener('keydown', keyHandler);
                modal.remove();
            };

            const handleCancel = () => {
                console.log('ModalCancel: handleCancel called');
                onCancel();
                document.removeEventListener('keydown', keyHandler);
                modal.remove();
            };

            // Add event listeners with proper event delegation
            modal.addEventListener('click', (e) => {
                console.log('ModalCancel: Modal click detected:', e.target);
                
                // Check if clicked element or closest parent has data-action
                const actionElement = e.target.closest('[data-action]');
                console.log('ModalCancel: Action element found:', actionElement);
                
                if (actionElement) {
                    const action = actionElement.dataset.action;
                    console.log('ModalCancel: Action detected:', action);
                    
                    if (action === 'confirm') {
                        console.log('ModalCancel: Confirm button clicked');
                        handleConfirm();
                    } else if (action === 'cancel') {
                        console.log('ModalCancel: Cancel button clicked');
                        handleCancel();
                    }
                }
            });

            // Add keyboard event listeners
            const keyHandler = (e) => {
                if (e.key === 'Escape') {
                    console.log('ModalCancel: Escape key pressed, canceling');
                    e.preventDefault();
                    e.stopPropagation();
                    handleCancel();
                }
            };
            
            document.addEventListener('keydown', keyHandler);

            return { 
                hide: () => {
                    document.removeEventListener('keydown', keyHandler);
                    modal.remove();
                }
            };
        };

        // Add cancel form modal functionality
        Modal.showCancelFormModal = function(config = {}) {
            console.log('ModalCancel: showCancelFormModal called with config:', config);
            const {
                title = 'Cancelar Link',
                description = 'Tem certeza que deseja cancelar este link?',
                formData = {},
                formAction = '',
                onConfirm = () => {},
                onCancel = () => {}
            } = config;

            console.log('ModalCancel: Creating modal with title:', title, 'description:', description);
            console.log('ModalCancel: formData:', formData, 'formAction:', formAction);

            // Create modal HTML dynamically
            const modalId = 'dynamic-cancel-form-modal';
            
            // Remove existing modal if any
            const existingModal = document.getElementById(modalId);
            if (existingModal) {
                console.log('ModalCancel: Removing existing modal');
                existingModal.remove();
            }

            // Create form inputs from formData
            const formInputs = Object.entries(formData).map(([key, value]) => {
                return `<input type="hidden" name="${key}" value="${value}">`;
            }).join('');

            console.log('ModalCancel: Generated form inputs:', formInputs);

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
                            <svg class="mx-auto mb-4 text-orange-500 w-12 h-12" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                            </svg>
                            
                            <p class="text-sm text-gray-600 mb-4">${description}</p>
                            
                            <div class="bg-yellow-50 border border-yellow-300 rounded-lg p-3 mb-4">
                                <div class="flex flex-col items-center text-center">
                                    
                                    <div class="text-sm">
                                        <p class="text-yellow-800 font-medium">Esta operação não pode ser desfeita.</p>
                                        <p class="text-yellow-800 mt-1">O link será inabilitado permanentemente e não estará mais disponível para acesso pelo paciente.</p>
                                    </div>
                                </div>
                            </div>
                        </div>
                        
                        <form method="POST" action="${formAction}" class="flex justify-center space-x-3 mt-4">
                            ${formInputs}
                            <button type="button" data-action="cancel" class="px-4 py-2 bg-gray-200 hover:bg-gray-300 text-gray-800 rounded-lg text-sm">
                                Voltar
                            </button>
                            <button type="submit" class="px-4 py-2 bg-orange-500 hover:bg-orange-600 text-white rounded-lg text-sm">
                                Cancelar
                            </button>
                        </form>
                    </div>
                </div>
            `;

            // Add modal to DOM
            document.body.insertAdjacentHTML('beforeend', modalHTML);
            const modal = document.getElementById(modalId);
            console.log('ModalCancel: Modal added to DOM with ID:', modalId);
            console.log('ModalCancel: Modal element found:', !!modal);

            // Handle form submission
            const form = modal.querySelector('form');
            console.log('ModalCancel: Form element found:', !!form);
            form.addEventListener('submit', (e) => {
                console.log('ModalCancel: Form submitted');
                onConfirm();
                // Don't prevent default - let form submit normally
            });

            const handleCancel = () => {
                console.log('ModalCancel: handleCancel called');
                onCancel();
                document.removeEventListener('keydown', keyHandler);
                modal.remove();
            };

            // Add event listeners
            modal.addEventListener('click', (e) => {
                const actionElement = e.target.closest('[data-action]');
                
                if (actionElement) {
                    const action = actionElement.dataset.action;
                    
                    if (action === 'cancel') {
                        console.log('ModalCancel: Cancel button clicked');
                        handleCancel();
                    }
                }
            });

            // Add direct event listeners to cancel buttons
            const cancelButtons = modal.querySelectorAll('[data-action="cancel"]');
            cancelButtons.forEach(button => {
                button.addEventListener('click', (e) => {
                    console.log('ModalCancel: Direct cancel button listener triggered');
                    e.preventDefault();
                    e.stopPropagation();
                    handleCancel();
                });
            });

            // Add keyboard event listeners
            const keyHandler = (e) => {
                if (e.key === 'Escape') {
                    console.log('ModalCancel: Escape key pressed, canceling');
                    e.preventDefault();
                    e.stopPropagation();
                    handleCancel();
                }
            };
            
            document.addEventListener('keydown', keyHandler);

            return { 
                hide: () => {
                    document.removeEventListener('keydown', keyHandler);
                    modal.remove();
                }
            };
        };

        console.log('ModalCancel: Cancel modal functionality loaded');
        console.log('ModalCancel: Modal.showCancelModal exists:', !!Modal.showCancelModal);
        console.log('ModalCancel: Modal.showCancelFormModal exists:', !!Modal.showCancelFormModal);
        console.log('ModalCancel: Modal class methods:', Object.getOwnPropertyNames(Modal));
    } else {
        console.error('ModalCancel: Modal class not available');
    }
}); 