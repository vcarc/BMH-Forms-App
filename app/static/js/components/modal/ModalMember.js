// ModalMember.js - Member modal functionality 
// Recreates the original modal HTML structure with LabelManager integration

import { Modal } from './Modal.js';
import { setupCPFFormatting } from '../../utils/formHelpers.js';

// Add member modal functionality to Modal class
Modal.showMemberModal = function(config = {}) {
    const {
        mode = 'add', // 'add' or 'edit'
        memberData = {},
        onSubmit = () => {},
        onCancel = () => {}
    } = config;

    // console.log(`ModalMember: Showing ${mode} member modal with data:`, memberData);

    // Configuration based on mode
    const modalConfig = {
        add: {
            title: 'Adicionar Novo Usuário',
            submitText: 'Adicionar Usuário',
            action: '/admin/adicionar-membro',
            checkboxPrefix: 'add_',
            labelPrefix: 'add-'
        },
        edit: {
            title: 'Editar Usuário',
            submitText: 'Salvar Alterações', 
            action: '/admin/editar-membro',
            checkboxPrefix: 'edit_',
            labelPrefix: ''
        }
    };

    const currentConfig = modalConfig[mode];
    if (!currentConfig) {
        console.error('ModalMember: Invalid modal mode:', mode);
        return;
    }

    const modalId = 'dynamic-member-modal';
    
    // Remove existing modal if any
    const existingModal = document.getElementById(modalId);
    if (existingModal) {
        existingModal.remove();
    }

    // Generate the original-style modal HTML
    const modalHTML = `
        <div id="${modalId}" class="fixed inset-0 bg-gray-500 bg-opacity-75 flex items-center justify-center z-50">
            <div class="bg-white rounded-lg shadow-xl max-w-md w-full mx-2 p-6">
                <div class="flex justify-between items-center mb-4">
                    <h3 class="text-lg font-medium text-gray-900">${currentConfig.title}</h3>
                    <button type="button" class="text-gray-400 hover:text-gray-500" data-action="cancel">
                        <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                        </svg>
                    </button>
                </div>
                
                <form id="dynamic-member-form" class="space-y-4">
                    ${mode === 'edit' ? `<input type="hidden" id="${currentConfig.checkboxPrefix}member_id" name="member_id" value="${memberData.id || ''}">` : ''}
                    
                    <!-- Nome Completo -->
                    <div>
                        <label for="${currentConfig.checkboxPrefix}full_name" class="block text-sm font-medium text-gray-700 mb-1">Nome Completo *</label>
                        <input type="text" id="${currentConfig.checkboxPrefix}full_name" name="full_name" 
                               value="${memberData.name || ''}" required
                               class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
                    </div>
                    
                    <!-- CPF -->
                    <div>
                        <label for="${currentConfig.checkboxPrefix}cpf" class="block text-sm font-medium text-gray-700 mb-1">CPF *</label>
                        <input type="text" id="${currentConfig.checkboxPrefix}cpf" name="cpf" 
                               value="${memberData.cpf || ''}" required
                               placeholder="000.000.000-00"
                               inputmode="numeric"
                               class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
                    </div>
                    
                    <!-- Email -->
                    <div>
                        <label for="${currentConfig.checkboxPrefix}email" class="block text-sm font-medium text-gray-700 mb-1">Email (opcional)</label>
                        <input type="email" id="${currentConfig.checkboxPrefix}email" name="email" 
                               value="${memberData.email || ''}"
                               class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
                    </div>
                    
                    <!-- ID DAV -->
                    <div>
                        <label for="${currentConfig.checkboxPrefix}id_dav" class="block text-sm font-medium text-gray-700 mb-1">
                            ID DAV ${memberData.isCvsMember ? '*' : '(opcional)'}
                        </label>
                        <input type="text" id="${currentConfig.checkboxPrefix}id_dav" name="id_dav" 
                               value="${memberData.idDav || ''}"
                               ${memberData.isCvsMember ? 'required' : ''}
                               class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
                    </div>
                    
                    <!-- CVS Member Checkbox with LabelManager Structure -->
                    <div class="space-y-2">
                        <div class="flex items-center">
                            <input type="checkbox" id="${currentConfig.checkboxPrefix}is_cvs_member" name="is_cvs_member" 
                                   ${memberData.isCvsMember ? 'checked' : ''}
                                   data-initial-state="${memberData.isCvsMember || false}"
                                   class="h-4 w-4 text-[#eee651] focus:ring-[#eee651] border-gray-300 rounded">
                            <label for="${currentConfig.checkboxPrefix}is_cvs_member" id="${currentConfig.labelPrefix}cvs-member-label" class="ml-2 block text-sm">
                                <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-800">
                                    Membro CVS
                                </span>
                            </label>
                        </div>
                        
                        <!-- CVS Warning -->
                        <div id="${currentConfig.labelPrefix}cvs-warning" class="hidden">
                            <div class="bg-yellow-50 border border-yellow-300 rounded-lg p-3 mb-4">
                                <div class="flex flex-col items-center text-center">
                                    <svg class="w-5 h-5 text-yellow-500 mb-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                                    </svg>
                                    <div class="text-sm">
                                        <p class="text-yellow-800 font-medium">Removendo o status de membro CVS removerá o acesso a funcionalidades específicas.</p>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>
                    
                    <!-- Admin Checkbox with LabelManager Structure -->
                    <div class="space-y-2">
                        <div class="flex items-center">
                            <input type="checkbox" id="${currentConfig.checkboxPrefix}is_admin" name="is_admin" 
                                   ${memberData.isAdmin ? 'checked' : ''}
                                   data-initial-state="${memberData.isAdmin || false}"
                                   class="h-4 w-4 text-[#eee651] focus:ring-[#eee651] border-gray-300 rounded">
                            <label for="${currentConfig.checkboxPrefix}is_admin" id="${currentConfig.labelPrefix}admin-label" class="ml-2 block text-sm">
                                <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-800">
                                    Administrador
                                </span>
                            </label>
                        </div>
                        
                        <!-- Admin Warning -->
                        <div id="${currentConfig.labelPrefix}admin-warning" class="hidden">
                            <div class="bg-yellow-50 border border-yellow-300 rounded-lg p-3 mb-4">
                                <div class="flex">
                                    <div class="flex-shrink-0">
                                        <svg class="w-5 h-5 text-yellow-500" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                                        </svg>
                                    </div>
                                    <div class="ml-3">
                                        <div class="admin-new-warning hidden">
                                            <p class="text-sm text-yellow-800">Concedendo privilégios de administrador. Este usuário terá acesso total ao sistema.</p>
                                        </div>
                                        <div class="admin-existing-warning hidden">
                                            <p class="text-sm text-yellow-800">Este usuário possui privilégios de administrador.</p>
                                        </div>
                                        <div class="admin-remove-warning hidden">
                                            <p class="text-sm text-yellow-800">Removendo privilégios de administrador. Este usuário perderá acesso de administrador.</p>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>
                    
                    <div class="flex justify-center space-x-3 mt-6">
                        <button type="button" data-action="cancel" class="px-4 py-2 bg-gray-200 hover:bg-gray-300 text-gray-800 rounded-lg text-sm">
                            Cancelar
                        </button>
                        <button type="submit" data-action="submit" class="px-4 py-2 bg-[#eee651] hover:bg-[#e8da2d] text-[#333333] rounded-lg text-sm font-medium">
                            ${currentConfig.submitText}
                        </button>
                    </div>
                </form>
            </div>
        </div>
    `;

    // Add modal to DOM
    document.body.insertAdjacentHTML('beforeend', modalHTML);
    const modal = document.getElementById(modalId);
    const form = document.getElementById('dynamic-member-form');

    // Initialize LabelManager after modal is in DOM
    setTimeout(() => {
        try {
            const labelManagerOptions = {
                cvsMemberCheckboxId: `${currentConfig.checkboxPrefix}is_cvs_member`,
                adminCheckboxId: `${currentConfig.checkboxPrefix}is_admin`,
                cvsMemberLabelId: `${currentConfig.labelPrefix}cvs-member-label`,
                adminLabelId: `${currentConfig.labelPrefix}admin-label`,
                cvsWarningId: `${currentConfig.labelPrefix}cvs-warning`,
                adminWarningId: `${currentConfig.labelPrefix}admin-warning`
            };
            
            // console.log(`ModalMember: Initializing LabelManager for ${mode} mode with:`, labelManagerOptions);
            
            if (window.LabelManager) {
                const labelManager = new window.LabelManager(labelManagerOptions);
                // console.log('ModalMember: LabelManager initialized successfully');
            } else {
                console.error('ModalMember: LabelManager not available');
            }
            
        } catch (error) {
            console.error('ModalMember: Error initializing LabelManager:', error);
        }
    }, 100);
    
    // Set form action and method upfront
    form.method = 'POST';
    form.action = currentConfig.action;
    
    // Setup form after DOM is ready
    setTimeout(() => {
        const cvsCheckbox = document.getElementById(`${currentConfig.checkboxPrefix}is_cvs_member`);
        const adminCheckbox = document.getElementById(`${currentConfig.checkboxPrefix}is_admin`);
        const idDavInput = document.getElementById(`${currentConfig.checkboxPrefix}id_dav`);
        const idDavLabel = document.querySelector(`label[for="${currentConfig.checkboxPrefix}id_dav"]`);
        
        if (!cvsCheckbox || !idDavInput || !idDavLabel) return;
        
        // Add hidden inputs for checkboxes so they're part of form submission
        const cvsHiddenInput = document.createElement('input');
        cvsHiddenInput.type = 'hidden';
        cvsHiddenInput.name = 'is_cvs_member';
        form.appendChild(cvsHiddenInput);
        
        const adminHiddenInput = document.createElement('input');
        adminHiddenInput.type = 'hidden';
        adminHiddenInput.name = 'is_admin';
        form.appendChild(adminHiddenInput);
        
        // Update both required attribute AND hidden input values
        const updateCvsState = () => {
            // Update required attribute for validation
            if (cvsCheckbox.checked) {
                idDavInput.required = true;
                idDavLabel.textContent = 'ID DAV *';
            } else {
                idDavInput.required = false;
                idDavLabel.textContent = 'ID DAV (opcional)';
            }
            // Update hidden input for submission
            cvsHiddenInput.value = cvsCheckbox.checked ? 'on' : '';
        };
        
        const updateAdminState = () => {
            adminHiddenInput.value = adminCheckbox && adminCheckbox.checked ? 'on' : '';
        };
        
        cvsCheckbox.addEventListener('change', updateCvsState);
        if (adminCheckbox) adminCheckbox.addEventListener('change', updateAdminState);
        
        // Set initial states
        updateCvsState();
        updateAdminState();
    }, 150);
    
    // Handle form submission - browser validates BEFORE this is called
    const handleSubmit = (e) => {
        e.preventDefault();
        
        // At this point, browser has already validated!
        // Collect data for callback
        const cvsCheckbox = document.getElementById(`${currentConfig.checkboxPrefix}is_cvs_member`);
        const adminCheckbox = document.getElementById(`${currentConfig.checkboxPrefix}is_admin`);
        
        const formData = new FormData(form);
        const data = {};
        for (let [key, value] of formData.entries()) {
            data[key] = value;
        }
        data.is_cvs_member = cvsCheckbox ? cvsCheckbox.checked : false;
        data.is_admin = adminCheckbox ? adminCheckbox.checked : false;
        
        // Call user callback
        onSubmit(data);
        
        // Submit the form
        form.submit();
    };

    const handleCancel = () => {
        // console.log('ModalMember: Form cancelled');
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
                // console.log('ModalMember: Cancel button clicked');
                e.preventDefault();
                e.stopPropagation();
                handleCancel();
            } else if (action === 'submit') {
                // Let form submission handle this
                // console.log('ModalMember: Submit button clicked - form will handle');
            }
        } else if (e.target === modal) {
            // Backdrop click to close - DISABLED to prevent accidental closing
            // // console.log('ModalMember: Backdrop clicked');
            // handleCancel();
        }
    });

    // Keyboard support
    const keyHandler = (e) => {
        if (e.key === 'Escape') {
            // console.log('ModalMember: Escape key pressed');
            e.preventDefault();
            e.stopPropagation();
            handleCancel();
        }
    };
    
    document.addEventListener('keydown', keyHandler);
    
    // Auto-focus first input
    setTimeout(() => {
        const firstInput = modal.querySelector('input[type="text"], input[type="email"]');
        if (firstInput) {
            firstInput.focus();
        }
        
        // Setup CPF formatting
        const cpfInput = modal.querySelector(`#${currentConfig.checkboxPrefix}cpf`);
        if (cpfInput) {
            setupCPFFormatting(cpfInput);
        }
    }, 150);

    return { 
        hide: () => {
            document.removeEventListener('keydown', keyHandler);
            modal.remove();
        }
    };
};

// console.log('ModalMember: Member modal functionality loaded with LabelManager integration'); 