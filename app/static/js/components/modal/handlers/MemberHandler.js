// MemberHandler.js - Business logic for member modals
import { setupCPFFormatting } from '../../../utils/formHelpers.js';

export function handleMember(action, data, modal) {
    const {
        mode = action === 'member-add' ? 'add' : action === 'member-edit' ? 'edit' : 'add',
        memberData = {},
        onSubmit,
        onCancel
    } = data;
    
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
        console.error('MemberHandler: Invalid modal mode:', mode);
        return;
    }
    
    // Build form HTML
    const formHTML = `
        <form id="member-modal-form" class="sibling-space-y-4" method="POST" action="${currentConfig.action}">
            ${mode === 'edit' ? `<input type="hidden" id="${currentConfig.checkboxPrefix}member_id" name="member_id">` : ''}
            
            <!-- Nome Completo -->
            <div>
                <label for="${currentConfig.checkboxPrefix}full_name" class="block text-sm font-medium text-gray-700 mb-1">Nome Completo *</label>
                <input type="text" id="${currentConfig.checkboxPrefix}full_name" name="full_name" 
                       required
                       class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
            </div>
            
            <!-- CPF -->
            <div>
                <label for="${currentConfig.checkboxPrefix}cpf" class="block text-sm font-medium text-gray-700 mb-1">CPF *</label>
                <input type="text" id="${currentConfig.checkboxPrefix}cpf" name="cpf" 
                       required
                       placeholder="000.000.000-00"
                       inputmode="numeric"
                       class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
            </div>
            
            <!-- Email -->
            <div>
                <label for="${currentConfig.checkboxPrefix}email" class="block text-sm font-medium text-gray-700 mb-1">Email (opcional)</label>
                <input type="email" id="${currentConfig.checkboxPrefix}email" name="email" 

                       class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
            </div>
            
            <!-- ID DAV -->
            <div>
                <label for="${currentConfig.checkboxPrefix}id_dav" class="block text-sm font-medium text-gray-700 mb-1">
                    ID DAV ${memberData.isCvsMember ? '*' : '(opcional)'}
                </label>
                <input type="text" id="${currentConfig.checkboxPrefix}id_dav" name="id_dav" 

                       ${memberData.isCvsMember ? 'required' : ''}
                       class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
            </div>
            
            <!-- CVS Member Checkbox with LabelManager Structure -->
            <div class="sibling-space-y-2">
                <div class="flex items-center">
                    <input type="checkbox" id="${currentConfig.checkboxPrefix}is_cvs_member" name="is_cvs_member" 
                           ${memberData.isCvsMember ? 'checked' : ''}
                           data-initial-state="${memberData.isCvsMember ? 'true' : 'false'}"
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
            <div class="sibling-space-y-2">
                <div class="flex items-center">
                    <input type="checkbox" id="${currentConfig.checkboxPrefix}is_admin" name="is_admin" 
                           ${memberData.isAdmin ? 'checked' : ''}
                           data-initial-state="${memberData.isAdmin ? 'true' : 'false'}"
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
        </form>
    `;
    
    modal.show({
        title: currentConfig.title,
        body: formHTML,
        confirmText: currentConfig.submitText,
        confirmClass: 'px-4 py-2 bg-[#eee651] hover:bg-[#e8da2d] text-[#333333] rounded-lg text-sm font-medium',
        onConfirm: () => {
            const form = document.getElementById('member-modal-form');
            if (!form) return false;
            
            // Browser validation happens first
            if (!form.checkValidity()) {
                form.reportValidity();
                return false;
            }
            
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
            if (onSubmit) {
                onSubmit(data);
            }
            
            // Submit the form
            const csrfInput = document.createElement('input');
            csrfInput.type = 'hidden';
            csrfInput.name = 'csrf_token';
            csrfInput.value = document.querySelector('meta[name="csrf-token"]').content;
            form.appendChild(csrfInput);
            form.submit();
            return true;
        },
        onClose: () => {
            if (onCancel) {
                onCancel();
            }
        }
    });
    
    // The member's data is set as values, not written into the markup: names and emails come from imports and may contain any character.
    const prefix = currentConfig.checkboxPrefix;
    [['member_id', memberData.id], ['full_name', memberData.name], ['cpf', memberData.cpf], ['email', memberData.email], ['id_dav', memberData.idDav]]
        .forEach(([field, value]) => {
            const input = document.getElementById(`${prefix}${field}`);
            if (input) input.value = value || '';
        });

    // Initialize LabelManager and setup after modal is shown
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
            
            if (window.LabelManager) {
                new window.LabelManager(labelManagerOptions);
            } else {
                console.error('MemberHandler: LabelManager not available');
            }
        } catch (error) {
            console.error('MemberHandler: Error initializing LabelManager:', error);
        }
        
        // Setup form state management
        const form = document.getElementById('member-modal-form');
        const cvsCheckbox = document.getElementById(`${currentConfig.checkboxPrefix}is_cvs_member`);
        const adminCheckbox = document.getElementById(`${currentConfig.checkboxPrefix}is_admin`);
        const idDavInput = document.getElementById(`${currentConfig.checkboxPrefix}id_dav`);
        const idDavLabel = document.querySelector(`label[for="${currentConfig.checkboxPrefix}id_dav"]`);
        
        if (form && cvsCheckbox && idDavInput && idDavLabel) {
            // Add hidden inputs for checkboxes
            const cvsHiddenInput = document.createElement('input');
            cvsHiddenInput.type = 'hidden';
            cvsHiddenInput.name = 'is_cvs_member';
            form.appendChild(cvsHiddenInput);
            
            const adminHiddenInput = document.createElement('input');
            adminHiddenInput.type = 'hidden';
            adminHiddenInput.name = 'is_admin';
            form.appendChild(adminHiddenInput);
            
            // Update CVS state
            const updateCvsState = () => {
                if (cvsCheckbox.checked) {
                    idDavInput.required = true;
                    idDavLabel.textContent = 'ID DAV *';
                } else {
                    idDavInput.required = false;
                    idDavLabel.textContent = 'ID DAV (opcional)';
                }
                cvsHiddenInput.value = cvsCheckbox.checked ? 'on' : '';
            };
            
            const updateAdminState = () => {
                adminHiddenInput.value = adminCheckbox && adminCheckbox.checked ? 'on' : '';
            };
            
            cvsCheckbox.addEventListener('change', updateCvsState);
            if (adminCheckbox) adminCheckbox.addEventListener('change', updateAdminState);
            
            updateCvsState();
            updateAdminState();
        }
        
        // Setup CPF formatting
        const cpfInput = document.getElementById(`${currentConfig.checkboxPrefix}cpf`);
        if (cpfInput) {
            setupCPFFormatting(cpfInput);
        }
        
        // Auto-focus first input
        const firstInput = document.getElementById(`${currentConfig.checkboxPrefix}full_name`);
        if (firstInput) {
            firstInput.focus();
        }
    }, 150);
}

// Direct function call support (for backward compatibility)
export async function showMemberModal(config = {}) {
    const { modal } = await import('../Modal.js');
    handleMember(config.mode || 'add', config, modal);
}



