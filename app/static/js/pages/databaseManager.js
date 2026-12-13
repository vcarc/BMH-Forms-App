/**
 * Database Manager Page JavaScript
 * Handles member management, patient details, modals, and search functionality
 * Follows established app architecture with single class pattern
 */

const escapeHtml = (value) => window.PatientCard.escape(value);
const debug = window.debugLogger || { log: () => {}, warn: () => {}, info: () => {}, error: (...a) => console.error(...a) };

class DatabaseManager {
    constructor() {
        debug.log('DatabaseManager: Constructor called');
        this.state = {
            currentProfessionalId: null,
            patientToDelete: null,
            professionalIdForDelete: null
        };
        
        this.components = {
            flashMessages: null,
            search: {},
            modals: {}
        };
        
        this.config = {
            urls: {
                patientsData: '/admin/patients-data',
                patientsDataTable: '/admin/patients-data-table',
                deletePatient: '/admin/delete-patient',
                deleteAllPatients: '/admin/delete-all-patients',
                deleteMember: '/admin/excluir-membro'
            }
        };
        
        this.init();
    }

    /**
     * Initialize all functionality
     */
    init() {
        debug.log('DatabaseManager: init() called');
        try {
            this.initializeComponents();
            debug.log('DatabaseManager: Components initialized');
        this.initializeModals().then(() => {
            debug.log('DatabaseManager: Modals initialized');
        });
            this.initializeEventListeners();
            debug.log('DatabaseManager: Event listeners initialized');
            this.exposeGlobalMethods();
            debug.log('DatabaseManager: All initialization complete');
            
            // Debug: Check if delete-all button exists
            this.debugDeleteAllButton();
        } catch (error) {
            debug.error('DatabaseManager: Initialization error:', error);
        }
    }

    /**
     * Initialize reusable components
     */
    initializeComponents() {
        debug.log('DatabaseManager: Initializing components');
        // Tab System
        if (window.TabToggle) {
            window.TabToggle.initializeAll();
            debug.log('DatabaseManager: TabToggle initialized');
            
            // Set initial active tab based on current member_type
            this.setInitialActiveTab();
        }

        // Search Components
        if (window.Search) {
            const memberSearch = document.getElementById('memberSearch');
            if (memberSearch) {
                this.components.search.member = new window.Search(memberSearch);
                debug.log('DatabaseManager: Member search component initialized');
            }

            const patientSearch = document.querySelector('[data-search-target="patients-container"]');
            if (patientSearch) {
                this.components.search.patient = new window.Search(patientSearch);
                debug.log('DatabaseManager: Patient search component initialized');
            }
        }

        // Timestamp Converter
        if (window.TimestampConverter) {
            new window.TimestampConverter();
            debug.log('DatabaseManager: TimestampConverter initialized');
        }
    }

    /**
     * Initialize all modals with enhanced confirmation logic
     */
    async initializeModals() {
        debug.log('DatabaseManager: Initializing modals');
        
        // Wait for Modal to be available (modules load asynchronously)
        let modal = window.Modal;
        if (!modal) {
            await new Promise((resolve) => {
                const checkModal = setInterval(() => {
                    if (window.Modal) {
                        clearInterval(checkModal);
                        modal = window.Modal;
                        resolve();
                    }
                }, 50);
                setTimeout(() => {
                    clearInterval(checkModal);
                    resolve();
                }, 2000);
            });
        }
        
        if (!modal) {
            debug.warn('DatabaseManager: Modal component not available');
            return;
        }

        // Patient details modal now uses the universal app-modal from base.html
        // No special initialization needed
        debug.log('DatabaseManager: Patient details modal will use universal app-modal');

        // Modal event delegation is now handled automatically by ModalTrigger.js
        debug.log('DatabaseManager: Modal system initialized');
    }

    /**
     * Initialize all event listeners using data attributes
     */
    initializeEventListeners() {
        debug.log('DatabaseManager: Initializing event listeners');
        document.addEventListener('click', (e) => {
            if (e.target.textContent && e.target.textContent.includes('Excluir Usuários')) {
                debug.log('DatabaseManager: EARLY CAPTURE - Delete-all button clicked!', e.target);
                debug.log('DatabaseManager: Event defaultPrevented:', e.defaultPrevented);
                debug.log('DatabaseManager: Event cancelBubble:', e.cancelBubble);
            }
        }, true); // Capture phase - runs before anyone else
        
        // Use event delegation with capture phase for higher priority over TabToggle
        document.addEventListener('click', (e) => this.handleGlobalClick(e), true);
        document.addEventListener('tabChanged', () => this.handleTabChange());

        // Patient details modal now uses new Modal.js system - no special handlers needed

        // Initialize accordion states - TabToggle will handle the interaction
        this.initializeAccordions();
        debug.log('DatabaseManager: Event listeners initialized');
    }

    /**
     * Handle global click events using data attributes
     */
    handleGlobalClick(e) {
        // Debug all clicks to see what's happening
        if (e.target.textContent && e.target.textContent.includes('Excluir')) {
            debug.log('DatabaseManager: Click detected on element containing "Excluir":', e.target);
            debug.log('DatabaseManager: Element data-action:', e.target.getAttribute('data-action'));
            debug.log('DatabaseManager: Element classes:', e.target.className);
        }
        
        const target = e.target.closest('[data-action]');
        if (!target) {
            // Only log if it's potentially the delete button
            if (e.target.textContent && e.target.textContent.includes('Excluir Usuários')) {
                debug.log('DatabaseManager: "Excluir Usuários" clicked but no data-action found:', e.target);
            }
            return;
        }

        // Check if click is inside a modal - if so, don't interfere
        const modalElement = e.target.closest('#app-modal');
        if (modalElement) {
            debug.log('DatabaseManager: Click inside modal, ignoring to let modal handle it');
            return; // Let the modal handle its own events
        }

        // Always stop propagation for data-action elements to prevent conflicts
        e.stopPropagation();
        
        const action = target.getAttribute('data-action');
        
        debug.log('DatabaseManager: Button action:', action, 'Target:', target);
        
        switch (action) {
            case 'add-member':
                debug.log('DatabaseManager: Showing add member modal');
                this.showAddMemberModal();
                break;
            case 'delete-all':
                debug.log('DatabaseManager: Showing delete all modal');
                this.showDeleteAllModal();
                break;
            case 'edit-member':
                this.showEditMemberModal(target);
                break;
            case 'send-account-link':
                this.showAccountLinkModal(target);
                break;
            case 'delete-member':
                this.showDeleteMemberModal(target);
                break;
            case 'view-details':
                e.preventDefault();
                const professionalId = target.getAttribute('data-professional-id');
                this.showPatientDetailsModal(professionalId);
                break;
            case 'delete-patient':
                e.preventDefault();
                const patientId = target.getAttribute('data-patient-id');
                const patientName = target.getAttribute('data-patient-name');
                this.showDeletePatientModal(patientId, patientName);
                break;
            case 'delete-all-patients':
                e.preventDefault();
                const profId = target.getAttribute('data-professional-id');
                const profName = target.getAttribute('data-professional-name');
                this.showDeleteAllPatientsModal(profId, profName);
                break;
        }
    }

    /**
     * Handle tab change events
     */
    handleTabChange() {
        debug.log('DatabaseManager: Tab changed');
        if (this.components.search.member) {
            this.components.search.member.clear();
        }
    }

    /**
     * Initialize accordion functionality - TabToggle handles the interactions
     */
    initializeAccordions() {
        debug.log('DatabaseManager: Initializing accordions');
        // TabToggle's database-manager style will handle the initial state
        // Just ensure all patient content sections are properly initialized
        document.querySelectorAll('.patients-content').forEach(content => {
            // TabToggle will manage the display state
            content.style.maxHeight = '0px';
            content.style.opacity = '0';
            content.style.visibility = 'hidden';
        });
        debug.log('DatabaseManager: Accordions initialized');
    }

    /**
     * Set initial active tab based on URL parameters or default
     */
    setInitialActiveTab() {
        debug.log('DatabaseManager: Setting initial active tab');
        // Get member_type from URL parameters or use 'all' as default
        const urlParams = new URLSearchParams(window.location.search);
        const memberType = urlParams.get('type') || 'all';
        
        let activeTabId;
        let activeContentId;
        
        // Map member type to tab and content IDs
        switch (memberType) {
            case 'cvs':
                activeTabId = 'cvs-members-tab';
                activeContentId = 'cvs-members-table';
                break;
            case 'registered':
                activeTabId = 'non-cvs-members-tab';
                activeContentId = 'non-cvs-members-table';
                break;
            default:
                activeTabId = 'all-members-tab';
                activeContentId = 'all-members-table';
        }
        
        debug.log('DatabaseManager: Setting active tab:', { memberType, activeTabId, activeContentId });
        
        // Hide all tabs and content
        const allTabs = document.querySelectorAll('[data-toggle-type="tabs"]');
        const allContent = document.querySelectorAll('.member-table-container');
        
        allTabs.forEach(tab => {
            tab.classList.remove('text-gray-900', 'border-[#eee651]');
            tab.classList.add('text-gray-500', 'border-transparent');
        });
        
        allContent.forEach(content => {
            content.classList.add('hidden');
        });
        
        // Activate the correct tab and content
        const activeTab = document.getElementById(activeTabId);
        const activeContent = document.getElementById(activeContentId);
        
        if (activeTab && activeContent) {
            activeTab.classList.remove('text-gray-500', 'border-transparent');
            activeTab.classList.add('text-gray-900', 'border-[#eee651]');
            activeContent.classList.remove('hidden');
            debug.log('DatabaseManager: Active tab set successfully');
        } else {
            debug.warn('DatabaseManager: Could not find active tab or content elements');
        }
    }

    /**
     * Handle accordion open callback from TabToggle - supports lazy loading
     * Called with { targetId, content } parameters from TabToggle
     */
    async handleAccordionOpen({ targetId, content }) {
        if (!content) return;
        
        debug.log('DatabaseManager: Accordion opened:', { targetId });
        
            const professionalId = content.getAttribute('data-professional-id');
            const isLoaded = content.getAttribute('data-loaded') === 'true';
            
        // Find the trigger element to check if lazy loading is enabled
        const trigger = document.querySelector(`[data-accordion-target="${targetId}"]`);
        const lazyLoad = trigger ? trigger.getAttribute('data-lazy-load') === 'true' : false;
        
        debug.log('DatabaseManager: Accordion details:', { professionalId, isLoaded, lazyLoad });
        
        // Load data if needed and lazy loading is enabled
        if (lazyLoad && !isLoaded && professionalId) {
            debug.log('DatabaseManager: Loading patient data for accordion');
            await this.loadPatientDataTable(professionalId, content);
        }
    }

    // ===========================================
    // MEMBER MANAGEMENT METHODS
    // ===========================================

    /**
     * Show add member modal using new handler system
     */
    async showAddMemberModal() {
        debug.log('DatabaseManager: showAddMemberModal called');
        
        try {
            const { handleMember } = await import('../components/modal/handlers/MemberHandler.js');
            const { modal } = await import('../components/modal/Modal.js');
            
            handleMember('member-add', {
                mode: 'add',
                memberData: {}, // Empty data for new member
                onSubmit: (data) => {
                    debug.log('DatabaseManager: Add member submitted:', data);
                },
                onCancel: () => {
                    debug.log('DatabaseManager: Add member cancelled');
                }
            }, modal);
            
            debug.log('DatabaseManager: Add member modal shown successfully');
        } catch (error) {
            debug.error('Error showing add member modal:', error);
        }
    }

    /**
     * Show delete all users modal using new handler system
     */
    async showDeleteAllModal() {
        debug.log('DatabaseManager: showDeleteAllModal() called');
        try {
            const { handleDelete } = await import('../components/modal/handlers/DeleteHandler.js');
            const { modal } = await import('../components/modal/Modal.js');
            
            handleDelete('delete', {
                title: 'Excluir Usuários Não-Administradores',
                description: 'Esta ação irá remover permanentemente todos os usuários não-administradores e seus dados associados (pacientes, resultados de formulários e registros de email). Contas de administrador e seus dados serão preservados.',
                onConfirm: () => {
                    debug.log('DatabaseManager: Modal confirmed, submitting form');
                    const form = document.getElementById('delete-all-form');
                    debug.log('DatabaseManager: Form found:', form);
                    if (form) {
                        form.submit();
                    } else {
                        debug.error('DatabaseManager: delete-all-form not found');
                    }
                }
            }, modal);
            
            debug.log('DatabaseManager: Delete modal shown successfully');
        } catch (error) {
            debug.error('Error showing delete modal:', error);
        }
    }

    /**
     * Show edit member modal
     */
    /**
     * "Enviar link": the account creation link by email (saved and sent by the server) or WhatsApp (opened here, nothing saved).
     */
    async showAccountLinkModal(button) {
        const container = document.getElementById('members-tables-container');
        // The instance base.html already initialised: in development the page imports Modal.js under another URL
        // (without ?v=), whose own instance is created a moment later.
        const modal = window.Modal || (await import('../components/modal/Modal.js')).modal;
        const whatsappIcon = '<svg class="h-4 w-4 mr-2" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413Z"/></svg>';
        const body = `
            <form id="account-link-form" method="POST" data-validate novalidate class="sibling-space-y-4 text-left">
                <input type="hidden" name="csrf_token">
                <div>
                    <p class="text-sm font-medium text-gray-900" id="account-link-name"></p>
                    <p class="text-sm text-gray-600">Selecione como deseja enviar o link de cadastro.</p>
                </div>
                <div>
                    <label for="account-link-email" class="block text-sm font-medium text-gray-700 mb-1">Email</label>
                    <input type="email" id="account-link-email" name="email" required placeholder="nome@exemplo.com"
                           class="w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-hidden focus:ring-2 focus:ring-[#eee651] focus:border-[#eee651]">
                    <p class="text-xs text-gray-500 mt-1">O email fica salvo no cadastro.</p>
                </div>
                <div class="pt-4 border-t border-gray-200">
                    <button type="button" id="account-link-whatsapp" class="w-full inline-flex items-center justify-center px-4 py-2 bg-[#25D366] hover:bg-[#1EBE5B] text-[#333333] rounded-lg text-sm font-medium">
                        ${whatsappIcon}<span>Enviar pelo WhatsApp</span>
                    </button>
                </div>
            </form>`;
        modal.show({
            title: 'Enviar link de cadastro',
            body,
            confirmText: 'Enviar por email',
            confirmClass: 'px-4 py-2 bg-[#eee651] hover:bg-[#e8da2d] text-[#333333] rounded-lg text-sm font-medium',
            onConfirm: () => {
                // The page's Portuguese validation runs on submit; a valid form leaves the page, so the popup stays open meanwhile.
                const form = document.getElementById('account-link-form');
                if (form.querySelector('#account-link-email').checkValidity()) {
                    window.loadingStateManager?.setLoadingState(modal.confirm, null, modal.confirm, true);
                }
                form.requestSubmit();
                return false;
            }
        });

        // Names and emails come from imports: set as values and text, never written into the markup.
        const form = document.getElementById('account-link-form');
        const name = button.dataset.name || '';
        form.action = container.dataset.accountLinkUrl.replace('MEMBER_ID', encodeURIComponent(button.dataset.id));
        form.querySelector('[name="csrf_token"]').value = document.querySelector('meta[name="csrf-token"]')?.content || '';
        document.getElementById('account-link-name').textContent = name;
        document.getElementById('account-link-email').value = button.dataset.email || '';

        // WhatsApp opens with the message ready; the administrator chooses the contact and sends it. Nothing is saved or reported.
        document.getElementById('account-link-whatsapp').addEventListener('click', () => {
            const firstName = name.trim().split(/\s+/)[0] || '';
            const message = `Olá, ${firstName}! Seja bem-vindo(a) ao 360BMH.\n\n`
                + 'Para criar sua conta, acesse o link abaixo e:\n'
                + '1. Informe seu CPF\n2. Confira seu nome e email\n3. Crie uma senha\n\n'
                + `${container.dataset.accountUrl}\n\n`
                + 'Após o cadastro, você receberá um email para confirmar sua conta.';
            window.open(`https://wa.me/?text=${encodeURIComponent(message)}`, '_blank', 'noopener');
        });
    }

    async showEditMemberModal(button) {
        // Extract member data from button attributes
        const memberData = {
            id: button.dataset.id,
            name: button.dataset.name,
            cpf: button.dataset.cpf,
            email: button.dataset.email || '',
            idDav: button.dataset.idDav || '',
            isAdmin: button.dataset.isAdmin === 'true',
            isCvsMember: button.dataset.isCvsMember === 'true'
        };
        
        
        debug.log('DatabaseManager: showEditMemberModal called for:', memberData);
        
        try {
            const { handleMember } = await import('../components/modal/handlers/MemberHandler.js');
            const { modal } = await import('../components/modal/Modal.js');
            
            handleMember('member-edit', {
                mode: 'edit',
                memberData: memberData,
                onSubmit: (data) => {
                    debug.log('DatabaseManager: Edit member submitted:', data);
                },
                onCancel: () => {
                    debug.log('DatabaseManager: Edit member cancelled');
                }
            }, modal);
            
            debug.log('DatabaseManager: Edit member modal shown successfully');
        } catch (error) {
            debug.error('Error showing edit member modal:', error);
        }
    }

    /**
     * Show delete member modal using new handler system
     */
    async showDeleteMemberModal(button) {
        const memberId = button.dataset.id;
        const memberName = button.dataset.name;
        
        debug.log('DatabaseManager: showDeleteMemberModal called for:', { memberId, memberName });
        
        try {
            const { handleDelete } = await import('../components/modal/handlers/DeleteHandler.js');
            const { modal } = await import('../components/modal/Modal.js');
            
            handleDelete('delete', {
                title: 'Excluir Usuário',
                description: `Tem certeza que deseja excluir ${memberName}? Todos os dados do usuário, incluindo pacientes e resultados de formulários, serão removidos permanentemente.`,
                onConfirm: () => {
                    debug.log('DatabaseManager: Member delete confirmed, submitting form');
                    // Submit the delete form or make AJAX call
                    const form = document.createElement('form');
                    form.method = 'POST';
                    form.action = `/admin/excluir-membro/${memberId}`;
                    
                    form.appendChild(document.createElement('input'));
                    document.body.appendChild(form);
                    form.submit();
                }
            }, modal);
            
            debug.log('DatabaseManager: Delete member modal shown successfully');
        } catch (error) {
            debug.error('Error showing delete member modal:', error);
        }
    }

    // Removed handleDeleteMemberConfirmation - now handled by enhanced Modal.js

    // Removed handleEditMemberConfirmation - now handled by enhanced Modal.js with custom validation

    // Removed handleDeleteAllConfirmation - now handled by enhanced Modal.js

    /**
     * Delete member via form submission
     */
    deleteMember(memberId) {
        debug.log('DatabaseManager: Deleting member:', memberId);
        const form = document.createElement('form');
        form.method = 'POST';
        form.action = `${this.config.urls.deleteMember}/${memberId}`;
        document.body.appendChild(form);
        form.submit();
    }

    // LabelManager initialization is now handled directly in MemberHandler.js
    // when the member modal is created dynamically

    // ===========================================
    // PATIENT DETAILS MODAL METHODS
    // ===========================================

    /**
     * Show patient details modal using new Modal.js system
     */
    async showPatientDetailsModal(professionalId) {
        debug.log('DatabaseManager: showPatientDetailsModal called for:', professionalId);
        this.state.currentProfessionalId = professionalId;
        
        // Wait for Modal to be available
        let modal = window.Modal;
        if (!modal) {
            await new Promise((resolve) => {
                const checkModal = setInterval(() => {
                    if (window.Modal) {
                        clearInterval(checkModal);
                        modal = window.Modal;
                        resolve();
                    }
                }, 50);
                setTimeout(() => {
                    clearInterval(checkModal);
                    resolve();
                }, 2000);
            });
        }
        
        if (!modal) {
            debug.error('DatabaseManager: Modal not available');
            return;
        }
        
        // Show modal with loading state
        const loadingHTML = this.getLoadingHTML();
        const self = this; // Store reference for callbacks
        
        // Set up persistent event delegation for patient modal buttons
        if (!this.patientModalButtonHandler) {
            this.patientModalButtonHandler = (e) => {
                const button = e.target.closest('button');
                if (!button) return;
                
                debug.log('DatabaseManager: Button clicked in patient modal:', button.id, button);
                
                const buttonId = button.id;
                const action = button.getAttribute('data-action');
                
                if (buttonId === 'patient-modal-close-btn') {
                    e.preventDefault();
                    e.stopPropagation();
                    debug.log('DatabaseManager: Close button clicked');
                    self.hidePatientDetailsModal();
                } else if (buttonId === 'delete-all-patients-btn' || action === 'delete-all-patients') {
                    e.preventDefault();
                    e.stopPropagation();
                    debug.log('DatabaseManager: Delete all button clicked');
                    const profId = button.getAttribute('data-professional-id');
                    const profName = button.getAttribute('data-professional-name');
                    if (profId && profName) {
                        // Close patient details modal first, then show delete modal
                        self.hidePatientDetailsModal();
                        setTimeout(() => {
                            self.showDeleteAllPatientsModal(profId, profName);
                        }, 100);
                    }
                } else if (action === 'delete-patient') {
                    e.preventDefault();
                    e.stopPropagation();
                    debug.log('DatabaseManager: Delete patient button clicked');
                    const patientId = button.getAttribute('data-patient-id');
                    const patientName = button.getAttribute('data-patient-name');
                    if (patientId && patientName) {
                        // Close patient details modal first, then show delete modal
                        self.hidePatientDetailsModal();
                        setTimeout(() => {
                            self.showDeletePatientModal(patientId, patientName);
                        }, 100);
                    }
                }
            };
        }
        
        debug.log('DatabaseManager: Showing patient details modal');
        modal.show({
            title: '<h3 class="text-lg font-medium text-gray-900">Carregando...</h3>',
            body: `
                <div id="patients-scroll-area" class="overflow-y-auto p-4 sm:p-6" style="max-height: calc(100vh - 180px);">
                    <div id="patients-list-container">${loadingHTML}</div>
                </div>
                <div class="flex-shrink-0 flex flex-col sibling-space-y-2 sm:flex-row sm:justify-end sm:sibling-space-y-0 sm:sibling-space-x-3 p-4 sm:p-6 border-t border-gray-200">
                    <button type="button" id="patient-modal-close-btn" class="w-full sm:w-auto px-4 py-2 bg-gray-200 text-gray-800 rounded-lg hover:bg-gray-300">
                        Fechar
                    </button>
                </div>
            `,
            hideConfirm: true,
            hideCancel: true,
            preserveSize: true, // Don't reset size when showing patient details modal
            onClose: () => {
                debug.log('DatabaseManager: Patient modal onClose called');
                // Remove event handler when modal closes
                if (self.patientModalButtonHandler && modal.body) {
                    modal.body.removeEventListener('click', self.patientModalButtonHandler);
                }
                // Reset modal overlay positioning
                const overlay = document.querySelector('#app-modal');
                if (overlay) {
                    overlay.classList.remove('py-4');
                }
                // Reset modal container size and flex layout
                const container = document.querySelector('#app-modal > div');
                if (container) {
                    container.className = container.className.replace('max-w-2xl', 'max-w-md');
                    container.classList.remove('max-h-[100vh]', 'h-[95vh]', 'flex', 'flex-col', 'overflow-hidden');
                    
                    // Reset header row classes
                    const headerRow = container.querySelector('[data-modal-title]')?.parentElement;
                    if (headerRow) {
                        headerRow.classList.remove('flex-shrink-0');
                    }
                    
                    // Reset body wrapper classes
                    const modalBody = container.querySelector('[data-modal-body]');
                    if (modalBody) {
                        modalBody.classList.remove('flex-1', 'min-h-0', 'flex', 'flex-col', 'overflow-hidden');
                        modalBody.classList.add('mb-4');
                    }
                    const dynamicContent = container.querySelector('[data-modal-dynamic-content]');
                    if (dynamicContent) {
                        dynamicContent.classList.remove('flex-1', 'min-h-0', 'flex', 'flex-col', 'overflow-hidden');
                    }
                    
                    // Show the default buttons row again
                    const defaultButtonsRow = container.querySelector('[data-modal-cancel]')?.parentElement;
                    if (defaultButtonsRow) {
                        defaultButtonsRow.classList.remove('hidden');
                    }
                }
            }
        });
        
        // Attach persistent event delegation handler
        if (modal.body && this.patientModalButtonHandler) {
            modal.body.addEventListener('click', this.patientModalButtonHandler);
            debug.log('DatabaseManager: Event handler attached to modal body');
        } else {
            debug.error('DatabaseManager: Could not attach event handler - modal.body:', modal.body, 'handler:', this.patientModalButtonHandler);
        }
        
        // Update modal container to be larger and enable scroll (after show() to ensure it's not reset)
        const modalOverlay = document.querySelector('#app-modal');
        const modalContainer = document.querySelector('#app-modal > div');
        if (modalContainer) {
            // Make modal wider and enable flex layout for scroll
            modalContainer.className = modalContainer.className.replace(/max-w-\w+/g, 'max-w-2xl');
            modalContainer.classList.add('max-h-[100vh]', 'h-[95vh]', 'flex', 'flex-col', 'overflow-hidden');
            
            // Keep modal centered but allow full height
            if (modalOverlay) {
                modalOverlay.classList.add('py-4');
            }
            
            // Make header row (title + close button) not shrink
            const headerRow = modalContainer.querySelector('[data-modal-title]')?.parentElement;
            if (headerRow) {
                headerRow.classList.add('flex-shrink-0');
            }
            
            // Make body wrapper participate in flex layout for proper scrolling
            const modalBody = modalContainer.querySelector('[data-modal-body]');
            if (modalBody) {
                modalBody.classList.add('flex-1', 'min-h-0', 'flex', 'flex-col', 'overflow-hidden');
                modalBody.classList.remove('mb-4');
            }
            const dynamicContent = modalContainer.querySelector('[data-modal-dynamic-content]');
            if (dynamicContent) {
                dynamicContent.classList.add('flex-1', 'min-h-0', 'flex', 'flex-col', 'overflow-hidden');
            }
            
            // Hide the default buttons row (we use our own footer)
            const defaultButtonsRow = modalContainer.querySelector('[data-modal-cancel]')?.parentElement;
            if (defaultButtonsRow) {
                defaultButtonsRow.classList.add('hidden');
            }
        }
        
        // Store modal reference for updates
        this.patientDetailsModal = modal;
        
        // Load patient data
        await this.loadPatientData(professionalId);
    }

    /**
     * Load patient data via AJAX
     */
    async loadPatientData(professionalId) {
        debug.log('DatabaseManager: Loading patient data for:', professionalId);
        try {
            const response = await fetch(`${this.config.urls.patientsData}/${professionalId}`);
            const data = await response.json();
        
            if (data.success) {
                debug.log('DatabaseManager: Patient data loaded successfully');
                this.displayPatientData(data);
        } else {
                debug.error('DatabaseManager: Failed to load patient data');
                this.showPatientDataError('Erro ao carregar dados dos pacientes');
            }
        } catch (error) {
            debug.error('Error loading patient data:', error);
            this.showPatientDataError('Não foi possível carregar os dados dos pacientes. Tente novamente.');
        }
    }

    /**
     * Display patient data in modal using new Modal.js system
     */
    displayPatientData(data) {
        debug.log('DatabaseManager: Displaying patient data:', data);
        
        if (!this.patientDetailsModal) {
            debug.error('DatabaseManager: Patient details modal not available');
            return;
        }
        
        // Build header HTML (title element is already a div with flex-1, so we just need the content)
        const patientCount = data.patients.length;
        const headerHTML = `
            <h3 class="text-lg sm:text-xl font-semibold text-gray-900 truncate">Pacientes de ${escapeHtml(data.professional.name)}</h3>
            <p class="text-sm text-gray-600 truncate">${escapeHtml(data.professional.email)}</p>
            <p class="text-xs text-gray-500 mt-1">${patientCount} paciente${patientCount !== 1 ? 's' : ''} cadastrado${patientCount !== 1 ? 's' : ''}</p>
        `;
        
        // Build patients content
        let patientsHTML = '';
        if (data.patients.length === 0) {
            patientsHTML = this.getEmptyStateHTML();
        } else {
            patientsHTML = this.generatePatientsHTML(data.patients);
        }
        
        // Build footer with delete all button if there are patients
        const deleteAllBtnHTML = data.patients.length > 0 ? `
            <button type="button" id="delete-all-patients-btn" 
                    class="w-full sm:w-auto px-4 py-2 bg-red-600 text-white rounded-lg hover:bg-red-700 transition-colors text-sm"
                    data-action="delete-all-patients"
                    data-professional-id="${data.professional.id}"
                    data-professional-name="${escapeHtml(data.professional.name)}">
                Excluir Todos os Pacientes
            </button>
        ` : '<div></div>';
        
        const footerHTML = `
            <div class="flex-shrink-0 flex flex-col sibling-space-y-2 sm:flex-row sm:justify-between sm:items-center sm:sibling-space-y-0 p-4 sm:p-6 border-t border-gray-200">
                ${deleteAllBtnHTML}
                <button type="button" id="patient-modal-close-btn" class="w-full sm:w-auto px-4 py-2 bg-gray-200 text-gray-800 rounded-lg hover:bg-gray-300">
                    Fechar
                </button>
            </div>
        `;
        
        // Update modal content
        if (this.patientDetailsModal && this.patientDetailsModal.title) {
            this.patientDetailsModal.title.innerHTML = headerHTML;
        }
        
        if (this.patientDetailsModal && this.patientDetailsModal.dynamicContent) {
            this.patientDetailsModal.dynamicContent.innerHTML = `
                <div id="patients-scroll-area" class="overflow-y-auto p-4 sm:p-6">
                    <div id="patients-list-container">${patientsHTML}</div>
                </div>
                ${footerHTML}
            `;
            
            // Set explicit max-height on scroll area for reliable scrolling
            const scrollArea = document.getElementById('patients-scroll-area');
            if (scrollArea) {
                scrollArea.style.maxHeight = 'calc(100vh - 180px)';
            }
            
            // Event delegation is already set up in showPatientDetailsModal, 
            // so buttons should work automatically
        }
        
        // Initialize timestamp converter for new content
        if (window.TimestampConverter) {
            new window.TimestampConverter();
        }
    }

/**
     * Generate HTML for patients list using PatientCard component
     */
    generatePatientsHTML(patients) {
        debug.log('DatabaseManager: Generating patients HTML for:', patients.length, 'patients');
        if (!window.PatientCard) {
            debug.error('PatientCard component not loaded');
            return '<div class="text-center py-8 text-red-600">Não foi possível exibir os pacientes. Recarregue a página.</div>';
        }

        const patientCards = patients.map(patient => {
            // Create a copy of patient data to avoid modifying original
            const patientData = {
                ...patient,
                form_results: this.generateFormResultsHTML(patient.form_results)
            };
            return window.PatientCard.render(patientData);
        }).join('');
        
        return `<div class="sibling-space-y-4">${patientCards}</div>`;
    }

    /**
     * Generate HTML for form results
     */
    generateFormResultsHTML(formResults) {
        debug.log('DatabaseManager: Generating form results HTML for:', formResults.length, 'results');
        if (formResults.length === 0) {
            return '<p class="text-sm text-gray-500 text-center py-4">Nenhum formulário enviado ainda</p>';
        }
        
        let html = `
            <h4 class="text-sm font-medium text-gray-900 mb-3">Histórico de Formulários</h4>
            <div class="sibling-space-y-2">
        `;
        
        formResults.forEach(result => {
            const statusClass = result.submission_status === 'completed' 
                ? 'bg-green-100 text-green-800'
                : result.submission_status === 'cancelled'
                    ? 'bg-red-100 text-red-800'
                    : 'bg-yellow-100 text-yellow-800';
            
            const statusText = result.submission_status === 'completed'
                ? 'Concluído'
                : result.submission_status === 'cancelled'
                    ? 'Cancelado'
                    : 'Pendente';
            
            html += `
                <div class="flex justify-between items-center py-2 px-3 bg-gray-50 rounded-lg">
                    <div>
                        <span class="font-medium text-gray-900">${escapeHtml(result.form_name_display)}</span>
                        <span class="text-sm text-gray-500 ml-2 timestamp-local" data-utc="${result.created_at}" data-format="datetime">${result.created_at}</span>
                    </div>
                    <span class="px-3 py-1 text-xs rounded-full font-medium ${statusClass}">${statusText}</span>
                </div>
            `;
        });
        
        html += '</div>';
        return html;
    }

    /**
     * Show delete patient modal using new handler system
     */
    async showDeletePatientModal(patientId, patientName) {
        debug.log('DatabaseManager: showDeletePatientModal called for:', { patientId, patientName });
        try {
            const { handleDelete } = await import('../components/modal/handlers/DeleteHandler.js');
            const { modal } = await import('../components/modal/Modal.js');
            
            handleDelete('delete', {
                title: 'Excluir Paciente',
                description: `Excluir o paciente ${patientName}? Todos os dados e histórico de formulários serão removidos permanentemente.`,
                onConfirm: () => {
                    this.deletePatientById(patientId);
                }
            }, modal);
        } catch (error) {
            debug.error('Error showing delete patient modal:', error);
        }
    }

    /**
     * Show delete all patients modal using new handler system
     */
    async showDeleteAllPatientsModal(professionalId, professionalName) {
        debug.log('DatabaseManager: showDeleteAllPatientsModal called for:', { professionalId, professionalName });
        try {
            const { handleDelete } = await import('../components/modal/handlers/DeleteHandler.js');
            const { modal } = await import('../components/modal/Modal.js');
            
            handleDelete('delete', {
                title: 'Excluir Todos os Pacientes',
                description: `Excluir TODOS os pacientes de ${professionalName}? Todo o histórico e dados serão perdidos permanentemente.`,
                onConfirm: () => {
                    this.deleteAllPatientsForProfessional(professionalId);
                }
            }, modal);
        } catch (error) {
            debug.error('Error showing delete all patients modal:', error);
        }
    }

    /**
     * Delete patient by ID via AJAX
     */
    async deletePatientById(patientId) {
        if (!patientId) return;
        
        debug.log('DatabaseManager: Deleting patient by ID:', patientId);
        try {
            const response = await fetch(`${this.config.urls.deletePatient}/${patientId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' }
            });
            const data = await response.json();
            
            if (data.success) {
                debug.log('DatabaseManager: Patient deleted successfully');
                this.showPatientDetailsModal(this.state.currentProfessionalId); // Refresh modal
                setTimeout(() => window.location.reload(), 1000);
            } else {
                debug.error('DatabaseManager: Failed to delete patient');
                // Error will be handled by Flask flash message in the response
                window.location.reload();
            }
        } catch (error) {
            debug.error('Error deleting patient:', error);
            // Error will be handled by Flask flash message in the response
            window.location.reload();
        }
    }

    /**
     * Delete all patients for a professional via AJAX
     */
    async deleteAllPatientsForProfessional(professionalId) {
        if (!professionalId) return;
        
        debug.log('DatabaseManager: Deleting all patients for professional:', professionalId);
        try {
            const response = await fetch(`${this.config.urls.deleteAllPatients}/${professionalId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' }
            });
            const data = await response.json();
            
            if (data.success) {
                debug.log('DatabaseManager: All patients deleted successfully');
                this.hidePatientDetailsModal();
                setTimeout(() => window.location.reload(), 1000);
            } else {
                debug.error('DatabaseManager: Failed to delete all patients');
                // Error will be handled by Flask flash message in the response
                window.location.reload();
            }
        } catch (error) {
            debug.error('Error deleting all patients:', error);
            // Error will be handled by Flask flash message in the response
            window.location.reload();
        }
        
        this.state.professionalIdForDelete = null;
    }

    /**
     * Hide patient details modal
     */
    hidePatientDetailsModal() {
        debug.log('DatabaseManager: Hiding patient details modal');
        if (this.patientDetailsModal) {
            // Remove event handler
            if (this.patientModalButtonHandler && this.patientDetailsModal.body) {
                this.patientDetailsModal.body.removeEventListener('click', this.patientModalButtonHandler);
            }
            this.patientDetailsModal.hide();
            // Reset modal container size
            const modalContainer = document.querySelector('#app-modal > div');
            if (modalContainer) {
                modalContainer.className = modalContainer.className.replace('max-w-2xl', 'max-w-md');
            }
        }
    }

    /**
     * Show error in patient data area
     */
    showPatientDataError(message) {
        debug.error('DatabaseManager: Showing patient data error:', message);
        const container = document.getElementById('patients-list-container');
        if (container) {
            container.innerHTML = `
                <div class="text-center py-8 text-red-600">
                    <p>Erro: ${escapeHtml(message)}</p>
                    <button onclick="window.location.reload()" class="mt-2 text-[#333333] bg-[#eee651] hover:bg-[#e8da2d] px-3 py-1 rounded text-sm">
                        Tentar Novamente
                    </button>
                </div>
            `;
        }
    }

    // ===========================================
    // ACCORDION METHODS (TabToggle Integration)
    // ===========================================

    /**
     * Load patient data table for accordion
     */
    async loadPatientDataTable(professionalId, contentElement, page = 1) {
        debug.log('DatabaseManager: Loading patient data table for:', { professionalId, page });
        try {
            const response = await fetch(`${this.config.urls.patientsDataTable}/${professionalId}?page=${page}`);
            
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}: ${response.statusText}`);
            }
            
            const data = await response.json();
            
            if (data.success) {
                debug.log('DatabaseManager: Patient data table loaded successfully');
                const tableHTML = this.buildPatientTableHTML(data.patients, data.professional, data.pagination);
                contentElement.innerHTML = tableHTML;
                contentElement.setAttribute('data-loaded', 'true');
                
                // Convert timestamps in newly loaded content
        if (window.TimestampConverter) {
            new window.TimestampConverter();
        }
            } else {
                debug.warn('DatabaseManager: Patient data table load failed');
                contentElement.innerHTML = this.getEmptyStateHTML();
            }
        } catch (error) {
            debug.error('Error loading patient data:', error);
            contentElement.innerHTML = `
                <div class="p-4 text-center">
                    <p class="text-red-600">Não foi possível carregar os dados dos pacientes. Tente novamente.</p>
                    <button onclick="window.location.reload()" class="mt-2 text-[#333333] bg-[#eee651] hover:bg-[#e8da2d] px-3 py-1 rounded text-sm">
                        Tentar Novamente
                                </button>
                </div>
            `;
        }
    }

    /**
     * Build patient table HTML for accordion
     */
    buildPatientTableHTML(patients, professional, pagination) {
        debug.log('DatabaseManager: Building patient table HTML for:', { patientsCount: patients?.length, professional, pagination });
        if (!patients || patients.length === 0) {
            return this.getEmptyStateHTML();
        }

        let tableHTML = `
            <div class="overflow-x-auto">
                <table class="min-w-full sibling-divide-y divide-gray-200">
                    <thead class="bg-gray-50">
                        <tr>
                            <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Paciente</th>
                            <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Email</th>
                            <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Último Envio</th>
                            <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Progresso</th>
                            <th class="px-4 py-2 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Atividade</th>
                        </tr>
                    </thead>
                    <tbody class="bg-white sibling-divide-y divide-gray-200">
        `;

        patients.forEach(patient => {
            const progressWidth = patient.forms_total_count > 0 
                ? Math.round((patient.forms_completed_count / patient.forms_total_count) * 100)
                : 0;
            
            const progressClass = progressWidth === 0 ? 'w-0' 
                : progressWidth === 100 ? 'w-full'
                : progressWidth >= 75 ? 'w-3/4'
                : progressWidth >= 50 ? 'w-1/2'
                : progressWidth >= 25 ? 'w-1/4'
                : 'w-1/3';

            tableHTML += `
                <tr class="patient-row hover:bg-gray-50 transition-colors duration-200" 
                    data-patient-name="${escapeHtml(patient.name.toLowerCase())}"
                    data-professional-name="${escapeHtml(professional.name.toLowerCase())}">
                    <td class="px-4 py-3 text-sm font-medium text-gray-900">${escapeHtml(patient.name)}</td>
                    <td class="px-4 py-3 text-sm text-gray-500">${escapeHtml(patient.email)}</td>
                    <td class="px-4 py-3 text-sm text-gray-500">
                        ${patient.last_form_sent 
                            ? `<span class="timestamp-local" data-utc="${patient.last_form_sent}" data-format="datetime">${patient.last_form_sent}</span>`
                            : '-'
                        }
                    </td>
                    <td class="px-4 py-3 text-sm text-gray-500">
                        <div class="flex items-center">
                            <span class="mr-2">${patient.forms_completed_count}/${patient.forms_total_count}</span>
                            ${patient.forms_total_count > 0 
                                ? `<div class="w-16 bg-gray-200 rounded-full h-2">
                                     <div class="bg-[#eee651] h-2 rounded-full ${progressClass}"></div>
                                   </div>`
                                : ''
                            }
                    </div>
                    </td>
                    <td class="px-4 py-3 text-sm text-gray-500">
                        ${patient.latest_activity 
                            ? `<span class="timestamp-local" data-utc="${patient.latest_activity}" data-format="datetime">${patient.latest_activity}</span>`
                            : '<span class="text-gray-400">Nenhuma</span>'
                        }
                    </td>
                </tr>
            `;
        });
        
        tableHTML += `
                    </tbody>
                </table>
            </div>
        `;

        // Add simple pagination if there are multiple pages
        if (pagination && pagination.total_pages > 1) {
            tableHTML += `
                <div class="flex items-center justify-between px-4 py-3 bg-white border-t border-gray-200">
                    <div class="text-sm text-gray-700">
                        Mostrando ${((pagination.current_page - 1) * pagination.per_page) + 1} 
                        até ${Math.min(pagination.current_page * pagination.per_page, pagination.total_patients)} 
                        de ${pagination.total_patients} pacientes
                    </div>
                    <div class="flex sibling-space-x-2">
                        ${pagination.has_prev 
                            ? `<button onclick="window.databaseManager.loadPatientDataTable(${professional.id}, document.getElementById('patients-${professional.id}'), ${pagination.prev_num})" 
                                 class="px-3 py-1 text-sm bg-gray-200 hover:bg-gray-300 rounded">Anterior</button>`
                            : ''
                        }
                        <span class="px-3 py-1 text-sm text-gray-700">Página ${pagination.current_page} de ${pagination.total_pages}</span>
                        ${pagination.has_next 
                            ? `<button onclick="window.databaseManager.loadPatientDataTable(${professional.id}, document.getElementById('patients-${professional.id}'), ${pagination.next_num})" 
                                 class="px-3 py-1 text-sm bg-gray-200 hover:bg-gray-300 rounded">Próximo</button>`
                            : ''
                        }
                    </div>
                </div>
            `;
        }

        return tableHTML;
    }

    // ===========================================
    // UTILITY METHODS
    // ===========================================

    /**
     * Get loading HTML
     */
    getLoadingHTML() {
        return `
            <div class="text-center py-8">
                <div class="animate-spin rounded-full h-12 w-12 border-b-2 border-[#eee651] mx-auto"></div>
                <p class="mt-4 text-gray-600">Carregando dados dos pacientes...</p>
            </div>
        `;
    }

    /**
     * Get empty state HTML
     */
    getEmptyStateHTML() {
        return `
            <div class="p-8 text-center">
                <svg xmlns="http://www.w3.org/2000/svg" class="h-12 w-12 text-gray-400 mx-auto mb-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z" />
                </svg>
                <h3 class="text-lg font-medium text-gray-900 mb-2">Nenhum paciente cadastrado</h3>
                <p class="text-gray-500">Este profissional ainda não cadastrou pacientes.</p>
            </div>
        `;
    }

    // Removed clearAddMemberForm - now using built-in Modal.clearModalForm



    /**
     * Clear error styling from edit member form when modal is closed
     */
    clearEditMemberFormErrors() {
        debug.log('DatabaseManager: Clearing edit member form errors');
        const form = document.getElementById('edit-member-form');
        if (form) {
            // Clear any validation error styling
            const inputs = form.querySelectorAll('input, select, textarea');
            inputs.forEach(input => {
                input.classList.remove('border-red-500', 'border-red-300');
            });
        }
    }

    // LabelManager initialization moved to MemberHandler.js

    /**
     * Expose methods globally for compatibility and TabToggle integration
     */
    exposeGlobalMethods() {
        debug.log('DatabaseManager: Exposing global methods');
        // Make instance available globally for pagination callbacks and TabToggle
        window.databaseManager = this;
        
        // Expose specific methods that might be called from HTML/TabToggle
        window.loadPatientDataTable = (professionalId, element, page) => 
            this.loadPatientDataTable(professionalId, element, page);
            
        // Make accordion callback available for TabToggle (called from data-on-open attribute)
        window.databaseManagerHandleAccordionOpen = (params) => 
            this.handleAccordionOpen(params);
    }

    /**
     * Debug method to check delete-all button
     */
    debugDeleteAllButton() {
        debug.log('DatabaseManager: Debugging delete-all button...');
        
        // Check if button exists
        const deleteAllButton = document.querySelector('[data-action="delete-all"]');
        debug.log('DatabaseManager: Delete-all button found:', deleteAllButton);
        
        if (deleteAllButton) {
            debug.log('DatabaseManager: Button text:', deleteAllButton.textContent);
            debug.log('DatabaseManager: Button disabled:', deleteAllButton.disabled);
            debug.log('DatabaseManager: Button style.display:', deleteAllButton.style.display);
            debug.log('DatabaseManager: Button offsetParent:', deleteAllButton.offsetParent);
            debug.log('DatabaseManager: Button data-action:', deleteAllButton.getAttribute('data-action'));
            
            // Test manual click
            debug.log('DatabaseManager: Testing manual click...');
            deleteAllButton.addEventListener('click', (e) => {
                debug.log('DatabaseManager: Manual click listener triggered!', e);
            });
            
            // Check if anything is covering the button
            const rect = deleteAllButton.getBoundingClientRect();
            const elementAtPoint = document.elementFromPoint(
                rect.left + rect.width / 2, 
                rect.top + rect.height / 2
            );
            debug.log('DatabaseManager: Element at button center:', elementAtPoint);
            debug.log('DatabaseManager: Is element the button?', elementAtPoint === deleteAllButton);
            debug.log('DatabaseManager: Is element inside button?', deleteAllButton.contains(elementAtPoint));
            
            // Check CSS properties that might block clicks
            const computedStyle = window.getComputedStyle(deleteAllButton);
            debug.log('DatabaseManager: Button pointer-events:', computedStyle.pointerEvents);
            debug.log('DatabaseManager: Button z-index:', computedStyle.zIndex);
            debug.log('DatabaseManager: Button position:', computedStyle.position);
            debug.log('DatabaseManager: Button display:', computedStyle.display);
            debug.log('DatabaseManager: Button visibility:', computedStyle.visibility);
            
            // Try to force fix the pointer events
            if (computedStyle.pointerEvents === 'none') {
                debug.log('DatabaseManager: FIXING pointer-events: none issue!');
                deleteAllButton.style.pointerEvents = 'auto';
            }
            
            // Check button position details
            debug.log('DatabaseManager: Button getBoundingClientRect():', rect);
            debug.log('DatabaseManager: Window size:', { width: window.innerWidth, height: window.innerHeight });
            debug.log('DatabaseManager: Button in viewport?', 
                rect.left >= 0 && rect.top >= 0 && 
                rect.right <= window.innerWidth && rect.bottom <= window.innerHeight);
            
            // Check parent elements
            let parent = deleteAllButton.parentElement;
            let level = 0;
            while (parent && level < 5) {
                const parentStyle = window.getComputedStyle(parent);
                debug.log(`DatabaseManager: Parent ${level} (${parent.tagName}):`, {
                    overflow: parentStyle.overflow,
                    pointerEvents: parentStyle.pointerEvents,
                    position: parentStyle.position,
                    zIndex: parentStyle.zIndex
                });
                parent = parent.parentElement;
                level++;
            }
            
            // Add multiple event listeners as backup
            deleteAllButton.onclick = (e) => {
                debug.log('DatabaseManager: Direct onclick triggered!');
                e.preventDefault();
                e.stopPropagation();
                this.showDeleteAllModal();
            };
            
            deleteAllButton.addEventListener('mousedown', (e) => {
                debug.log('DatabaseManager: Mousedown triggered!');
                e.preventDefault();
                e.stopPropagation();
                this.showDeleteAllModal();
            });
            
            deleteAllButton.addEventListener('touchstart', (e) => {
                debug.log('DatabaseManager: Touchstart triggered!');
                e.preventDefault();
                e.stopPropagation();
                this.showDeleteAllModal();
            });
            
            // Try making button more "clickable" by adjusting CSS
            deleteAllButton.style.position = 'relative';
            deleteAllButton.style.pointerEvents = 'auto';
            // Removed z-index override - let it use natural stacking like add user button
            
            debug.log('DatabaseManager: Added multiple event listeners and force CSS');
            
            // Add keyboard shortcut as workaround - press 'D' to delete all
            document.addEventListener('keydown', (e) => {
                if (e.key.toLowerCase() === 'd' && e.ctrlKey) {
                    e.preventDefault();
                    debug.log('DatabaseManager: Keyboard shortcut triggered delete-all');
                    this.showDeleteAllModal();
                }
            });
            
            debug.log('DatabaseManager: WORKAROUND - Press Ctrl+D to delete all users');
        } else {
            debug.log('DatabaseManager: Button not found! Checking form...');
            const form = document.getElementById('delete-all-form');
            debug.log('DatabaseManager: Delete-all form found:', form);
            
            if (form) {
                debug.log('DatabaseManager: Form innerHTML:', form.innerHTML);
            }
        }
    }
}

// Initialize when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
    debug.log('DatabaseManager: DOM loaded, initializing...');
    try {
        const manager = new DatabaseManager();
        debug.log('DatabaseManager: Successfully initialized', manager);
    } catch (error) {
        debug.error('DatabaseManager: Initialization failed', error);
    }
});

// Make class available globally for debugging
window.DatabaseManager = DatabaseManager; 