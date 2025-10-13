/**
 * Criar Conta Page JavaScript
 * Handles multi-step registration wizard with CPF validation, 
 * server-side account checking, and password validation
 */

// ===========================================
// DEBUG CONFIGURATION
// ===========================================
const CRIAR_CONTA_DEBUG_MODE = false; // Set to false to disable all debug logging

// Debug utility function for CriarConta
const criarContaDebug = {
    log: (...args) => {
        if (CRIAR_CONTA_DEBUG_MODE) {
            // console.log('[CRIAR CONTA DEBUG]', ...args);
        }
    },
    error: (...args) => {
        if (CRIAR_CONTA_DEBUG_MODE) {
            console.error('[CRIAR CONTA DEBUG ERROR]', ...args);
        }
    },
    warn: (...args) => {
        if (CRIAR_CONTA_DEBUG_MODE) {
            console.warn('[CRIAR CONTA DEBUG WARN]', ...args);
        }
    },
    info: (...args) => {
        if (CRIAR_CONTA_DEBUG_MODE) {
            console.info('[CRIAR CONTA DEBUG INFO]', ...args);
        }
    }
};

class CriarContaWizard {
    constructor() {
        criarContaDebug.log('CriarContaWizard constructor called');
        this.currentStep = 1;
        this.emailValidationTimeout = null;
        this.initializeElements();
        this.attachEventListeners();
        this.initializeCustomCheckbox();
        criarContaDebug.log('CriarContaWizard initialization complete');
    }

    initializeElements() {
        criarContaDebug.log('initializeElements called');
        
        // Form elements
        this.form = document.getElementById('registration-form');
        this.cpfInput = document.getElementById('cpf');
        this.fullNameInput = document.getElementById('full-name');
        this.emailInput = document.getElementById('email');
        this.passwordInput = document.getElementById('password');
        this.confirmPasswordInput = document.getElementById('confirm-password');
        this.passwordMatch = document.getElementById('password-match');
        this.cvsBadge = document.getElementById('cvs-badge');
        this.cpfMessage = document.getElementById('cpf-message');
        this.cpfStatus = document.getElementById('cpf-status');
        this.emailMessage = document.getElementById('email-message');
        this.formLoading = document.getElementById('form-loading');
        
        // Step indicators
        this.step1Indicator = document.getElementById('step1-indicator');
        this.step2Indicator = document.getElementById('step2-indicator');
        this.step3Indicator = document.getElementById('step3-indicator');
        
        // Progress bars
        this.progress12 = document.getElementById('progress-1-2');
        this.progress23 = document.getElementById('progress-2-3');
        
        // Step content containers
        this.step1 = document.getElementById('step1');
        this.step2 = document.getElementById('step2');
        this.step3 = document.getElementById('step3');
        
        // Navigation buttons
        this.btnStep1 = document.getElementById('btn-step1');
        this.btnStep2 = document.getElementById('btn-step2');
        criarContaDebug.log('btnStep2 found:', this.btnStep2);
        criarContaDebug.log('btnStep2 HTML:', this.btnStep2?.outerHTML);
        
        this.btnBackStep1 = document.getElementById('btn-back-step1');
        this.btnBackStep2 = document.getElementById('btn-back-step2');
        this.btnCreate = document.getElementById('btn-create');
        
        // Pre-filled field indicators
        this.namePrefilledIcon = document.getElementById('name-prefilled-icon');
        this.emailPrefilledIcon = document.getElementById('email-prefilled-icon');
        
        // Password requirement elements
        this.reqLength = document.getElementById('req-length');
        this.iconLength = document.getElementById('icon-length');
        this.reqUppercase = document.getElementById('req-uppercase');
        this.iconUppercase = document.getElementById('icon-uppercase');
        this.reqLowercase = document.getElementById('req-lowercase');
        this.iconLowercase = document.getElementById('icon-lowercase');
        this.reqNumber = document.getElementById('req-number');
        this.iconNumber = document.getElementById('icon-number');
        this.reqSpecial = document.getElementById('req-special');
        this.iconSpecial = document.getElementById('icon-special');
        
        // Password strength meter elements
        this.strengthMeter = document.getElementById('password-strength-meter');
        this.strengthText = document.getElementById('strength-text');
        
        // Terms checkbox elements
        this.termsCheckbox = document.getElementById('terms');
        this.checkmarkSvg = this.termsCheckbox?.nextElementSibling?.nextElementSibling;
        this.checkboxBackground = this.termsCheckbox?.nextElementSibling;
    }

    attachEventListeners() {
        criarContaDebug.log('attachEventListeners called');
        criarContaDebug.log('btnStep2 element:', this.btnStep2);
        
        // CPF input formatting and validation
        this.cpfInput?.addEventListener('input', (e) => this.handleCPFInput(e));
        
        // Email validation - both real-time and on blur
        this.emailInput?.addEventListener('input', (e) => this.handleEmailInput(e));
        this.emailInput?.addEventListener('blur', (e) => this.validateEmail(e));
        
        // Pre-filled field tracking
        this.fullNameInput?.addEventListener('input', (e) => this.trackPrefilledName(e));
        this.emailInput?.addEventListener('input', (e) => this.trackPrefilledEmail(e));
        
        // Step navigation
        this.btnStep1?.addEventListener('click', () => this.handleStep1Click());
        
        // Add debug logging for step 2 button
        if (this.btnStep2) {
            criarContaDebug.log('Adding click listener to btnStep2');
            this.btnStep2.addEventListener('click', () => {
                criarContaDebug.log('btnStep2 clicked!');
                this.handleStep2Click();
            });
        } else {
            criarContaDebug.log('btnStep2 element not found!');
        }
        
        this.btnBackStep1?.addEventListener('click', () => this.showStep(1));
        this.btnBackStep2?.addEventListener('click', () => this.showStep(2));
        
        // Form submission
        this.form?.addEventListener('submit', (e) => this.handleFormSubmission(e));
        
        // Terms checkbox
        this.termsCheckbox?.addEventListener('change', (e) => this.handleTermsChange(e));
        
        // Password strength meter handling - set initial width from data attribute
        if (this.strengthMeter) {
            const initialWidth = this.strengthMeter.getAttribute('data-width') || '0';
            this.strengthMeter.style.width = initialWidth + '%';
        }
    }

    /**
     * CPF Input Handling
     */
    handleCPFInput(e) {
        let value = e.target.value.replace(/\D/g, '');
        if (value.length > 11) value = value.substring(0, 11);
        
        // Apply CPF mask
        if (value.length > 9) {
            value = value.replace(/^(\d{3})(\d{3})(\d{3})(\d{2})$/, '$1.$2.$3-$4');
        } else if (value.length > 6) {
            value = value.replace(/^(\d{3})(\d{3})(\d{3})$/, '$1.$2.$3');
        } else if (value.length > 3) {
            value = value.replace(/^(\d{3})(\d{3})$/, '$1.$2');
        }
        
        e.target.value = value;
        
        // If CPF has 11 digits (complete), validate it
        if (value.replace(/\D/g, '').length === 11) {
            this.validateCPF(value);
            this.checkExistingAccount(value);
        } else {
            this.clearCPFStatus();
        }
    }

    /**
     * CPF Validation
     */
    validateCPF(cpf) {
        const cleanCPF = cpf.replace(/\D/g, '');
        const isValid = cleanCPF.length === 11 && !(/^(\d)\1+$/.test(cleanCPF));
        
        if (isValid) {
            this.cpfStatus.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 text-green-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg>';
            this.cpfStatus.classList.remove('hidden');
        } else {
            this.showCPFError('CPF inválido');
        }
        
        return isValid;
    }

    /**
     * Server-side Account Checking
     */
    async checkExistingAccount(cpf) {
        this.showLoading(this.cpfStatus, true);
        
        try {
            const response = await fetch('/verificar-cpf', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                body: `cpf=${this.cpfInput.value}`
            });
            
            const data = await response.json();
            this.formLoading.classList.add('hidden');
            this.handleCPFValidationResponse(data);
            
        } catch (error) {
            criarContaDebug.error('Error:', error);
            this.formLoading.classList.add('hidden');
            this.showCPFError('Erro ao validar CPF. Tente novamente.');
            this.resetButtonState();
        }
    }

    /**
     * Handle CPF Validation Response
     */
    handleCPFValidationResponse(data) {
        if (data.valid) {
            this.showValidCPFState(data);
        } else {
            if (data.user_exists) {
                this.showUserExistsState(data);
            } else {
                this.showCPFError(data.message || 'CPF inválido. Verifique o formato.');
                this.resetButtonState();
            }
        }
    }

    /**
     * Show User Exists State
     */
    showUserExistsState(data) {
        this.cpfMessage.textContent = data.message || 'Um usuário com este CPF já existe.';
        this.cpfMessage.className = 'mt-1 text-sm text-red-500';
        this.cpfStatus.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 text-red-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>';
        this.cpfStatus.classList.remove('hidden');
        
        // Change button to "Login"
        const btnText = this.btnStep1.querySelector('span');
        btnText.textContent = 'Login';
        this.btnStep1.setAttribute('data-action', 'login');
        
        // Show login link in message (if provided in data)
        if (data.login_url) {
            this.cpfMessage.innerHTML = `${data.message} <a href="${data.login_url}" class="text-blue-600 hover:underline">Faça login aqui</a>.`;
        }
    }

    /**
     * Show Valid CPF State
     */
    showValidCPFState(data) {
        this.cpfMessage.textContent = 'CPF válido';
        this.cpfMessage.className = 'mt-1 text-sm text-green-500';
        this.cpfStatus.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 text-green-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg>';
        this.cpfStatus.classList.remove('hidden');
        
        // Set up the UI for pre-registered users or CVS members
        this.setupPreregisteredUserUI(data);
        
        // Reset button to normal state
        this.resetButtonState();
    }

    /**
     * Setup UI for pre-registered users
     */
    setupPreregisteredUserUI(userData) {
        // Show CVS badge if user is a CVS member
        if (userData.is_cvs_member) {
            this.cvsBadge?.classList.remove('hidden');
        }
        
        // Pre-fill name if available
        if (userData.full_name && this.fullNameInput) {
            this.fullNameInput.value = userData.full_name;
            this.namePrefilledIcon?.classList.remove('hidden');
            
            // Add hidden field to track pre-filled data
            this.addHiddenInput('prefilled_name', 'true');
            
            // Make name field read-only for CVS members
            if (userData.name_readonly) {
                this.fullNameInput.setAttribute('readonly', 'readonly');
                this.fullNameInput.classList.add('bg-gray-100', 'cursor-not-allowed');
                this.fullNameInput.classList.remove('focus:ring-[#eee651]');
            }
        }
        
        // Pre-fill email if available
        if (userData.email && userData.email.trim() && this.emailInput) {
            this.emailInput.value = userData.email;
            this.emailPrefilledIcon?.classList.remove('hidden');
            
            // Add hidden field to track pre-filled data
            this.addHiddenInput('prefilled_email', 'true');
        }
        
        // Add pre-registration identifier
        if (userData.preregistration_id) {
            this.addHiddenInput('preregistration_id', userData.preregistration_id);
        }
    }

    /**
     * Email Input Handling - Real-time validation
     */
    handleEmailInput(e) {
        const email = e.target.value;
        
        // Clear previous validation state
        this.clearEmailValidationState();
        
        // Basic email format validation
        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        if (email && !emailRegex.test(email)) {
            this.emailMessage.textContent = 'Por favor, insira um e-mail válido';
            this.emailMessage.className = 'mt-1 text-sm text-red-500';
            this.resetEmailButtonState();
            return;
        }
        
        // If email is valid format and has content, validate uniqueness
        if (email && emailRegex.test(email)) {
            // Add a small delay to avoid too many requests while typing
            clearTimeout(this.emailValidationTimeout);
            this.emailValidationTimeout = setTimeout(() => {
                this.validateEmailUniqueness(email);
            }, 300);
        }
    }

    /**
     * Email Validation
     */
    validateEmail(e) {
        const email = e.target.value;
        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        
        if (email && !emailRegex.test(email)) {
            this.emailMessage.textContent = 'Por favor, insira um e-mail válido';
            this.emailMessage.className = 'mt-1 text-sm text-red-500';
        } else {
            // Don't clear the message if there's already a validation message
            // This prevents clearing "já existe" messages when clicking out
            const currentMessage = this.emailMessage.textContent;
            if (!currentMessage || !currentMessage.includes('já existe')) {
                this.emailMessage.textContent = '';
                this.emailMessage.className = 'mt-1 text-sm';
            }
        }
    }

    /**
     * Server-side Email Validation
     */
    async validateEmailUniqueness(email) {
        if (!email || !email.trim()) {
            return { valid: false, message: 'Email é obrigatório.' };
        }

        try {
            const response = await fetch('/verificar-email', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                body: `email=${encodeURIComponent(email)}`
            });
            
            const data = await response.json();
            
            // Handle the response immediately
            this.handleEmailValidationResponse(data);
            
            return data;
            
        } catch (error) {
            criarContaDebug.error('Error validating email:', error);
            return { valid: false, message: 'Erro ao validar email. Tente novamente.' };
        }
    }

    /**
     * Handle Email Validation Response
     */
    handleEmailValidationResponse(data) {
        if (data.valid) {
            // Email is available or belongs to pre-registered user
            // Don't show green message, just reset button state
            this.resetEmailButtonState();
        } else {
            // Email already exists (fully registered user)
            this.showEmailExistsState(data);
        }
    }

    /**
     * Clear Email Validation State
     */
    clearEmailValidationState() {
        // Don't clear validation messages that are currently showing
        // This prevents clearing the message when clicking out or typing
        const currentMessage = this.emailMessage.textContent;
        if (currentMessage && (
            currentMessage.includes('já existe') || 
            currentMessage.includes('inválido') ||
            currentMessage.includes('obrigatório')
        )) {
            return; // Keep the current message
        }
        
        // Only clear if there's no important validation message
        this.emailMessage.textContent = '';
        this.emailMessage.className = 'mt-1 text-sm';
    }

    /**
     * Reset Email Button State to "Próximo"
     */
    resetEmailButtonState() {
        this.btnStep2.disabled = false;
        this.btnStep2.innerHTML = '<span>Próximo</span><svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 ml-2" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" /></svg>';
        this.btnStep2.setAttribute('data-action', 'next');
        
        // Remove any existing click handlers
        const oldBtn = this.btnStep2;
        const newBtn = oldBtn.cloneNode(true);
        oldBtn.parentNode.replaceChild(newBtn, oldBtn);
        this.btnStep2 = newBtn;
        
        // Add normal next step handler
        this.btnStep2.addEventListener('click', () => this.handleStep2Click());
    }

    /**
     * Track pre-filled name changes
     */
    trackPrefilledName(e) {
        if (this.namePrefilledIcon && !this.namePrefilledIcon.classList.contains('hidden')) {
            // If user modifies pre-filled name, hide the icon
            this.namePrefilledIcon.classList.add('hidden');
            // Remove the prefilled tracking
            const hiddenField = this.form.querySelector('input[name="prefilled_name"]');
            if (hiddenField) {
                hiddenField.remove();
            }
            
            // If name was read-only, make it editable again
            if (this.fullNameInput.hasAttribute('readonly')) {
                this.fullNameInput.removeAttribute('readonly');
                this.fullNameInput.classList.remove('bg-gray-100', 'cursor-not-allowed');
                this.fullNameInput.classList.add('focus:ring-[#eee651]');
            }
        }
    }

    /**
     * Track pre-filled email changes
     */
    trackPrefilledEmail(e) {
        if (this.emailPrefilledIcon && !this.emailPrefilledIcon.classList.contains('hidden')) {
            // If user modifies pre-filled email, hide the icon
            this.emailPrefilledIcon.classList.add('hidden');
            // Remove the prefilled tracking
            const hiddenField = this.form.querySelector('input[name="prefilled_email"]');
            if (hiddenField) {
                hiddenField.remove();
            }
        }
    }

    /**
     * Handle Step 1 Click
     */
    handleStep1Click() {
        const action = this.btnStep1.getAttribute('data-action');
        
        if (action === 'login') {
            // Redirect to login page with prefilled CPF
            const cpfValue = this.cpfInput.value;
            window.location.href = `/login?cpf=${encodeURIComponent(cpfValue)}`;
            return;
        }
        
        // Normal flow - validate CPF and proceed to step 2
        if (this.cpfInput.value.replace(/\D/g, '').length === 11) {
            this.showStep(2);
        } else {
            this.showCPFError('Por favor, insira um CPF válido');
        }
    }

    /**
     * Show Email Exists State
     */
    showEmailExistsState(data) {
        // Check if this is a pre-registered user (allowed to proceed)
        if (data.is_preregistered) {
            // Show success message for pre-registered user
            this.emailMessage.textContent = data.message;
            this.emailMessage.className = 'mt-1 text-sm text-green-500';
            
            // Keep button as "Próximo" to allow proceeding
            this.btnStep2.disabled = false;
            this.btnStep2.innerHTML = '<span>Próximo</span><svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 ml-2" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" /></svg>';
            this.btnStep2.setAttribute('data-action', 'next');
            
            // Remove any existing click handlers
            const oldBtn = this.btnStep2;
            const newBtn = oldBtn.cloneNode(true);
            oldBtn.parentNode.replaceChild(newBtn, oldBtn);
            this.btnStep2 = newBtn;
            
            // Add normal next step handler
            this.btnStep2.addEventListener('click', () => this.handleStep2Click());
            return;
        }
        
        // Show error message with login link if provided (for fully registered users)
        if (data.login_url) {
            this.emailMessage.innerHTML = `${data.message} <a href="${data.login_url}" class="text-blue-600 hover:underline">Faça login aqui</a>.`;
        } else {
            this.emailMessage.textContent = data.message;
        }
        this.emailMessage.className = 'mt-1 text-sm text-red-500';
        
        // Change button to "Login" with arrow icon
        this.btnStep2.disabled = false;
        this.btnStep2.innerHTML = '<span>Login</span><svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 ml-2" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" /></svg>';
        this.btnStep2.setAttribute('data-action', 'login');
        
        // Remove any existing click handlers
        const oldBtn = this.btnStep2;
        const newBtn = oldBtn.cloneNode(true);
        oldBtn.parentNode.replaceChild(newBtn, oldBtn);
        this.btnStep2 = newBtn;
        
        // Add new click handler
        const loginUrl = data.login_url || '/login';
        this.btnStep2.addEventListener('click', () => window.location.href = loginUrl);
    }

    async handleStep2Click() {
        criarContaDebug.log('handleStep2Click called');
        
        const action = this.btnStep2.getAttribute('data-action');
        criarContaDebug.log('Button action:', action);
        criarContaDebug.log('Button element:', this.btnStep2);
        
        if (action === 'login') {
            criarContaDebug.log('Redirecting to login page');
            // Redirect to login page with prefilled email
            const emailValue = this.emailInput.value;
            window.location.href = `/login?email=${encodeURIComponent(emailValue)}`;
            return;
        }
        
        // Validate required fields
        let isValid = true;
        
        criarContaDebug.log('Validating full name:', this.fullNameInput.value.trim());
        if (!this.fullNameInput.value.trim()) {
            criarContaDebug.log('Full name validation failed');
            isValid = false;
        }
        
        criarContaDebug.log('Validating email:', this.emailInput.value.trim());
        if (!this.emailInput.value.trim()) {
            criarContaDebug.log('Email validation failed - empty');
            isValid = false;
        }
        
        // Validate email format
        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        const emailValid = emailRegex.test(this.emailInput.value);
        criarContaDebug.log('Email format validation:', emailValid);
        if (!emailValid) {
            criarContaDebug.log('Email format validation failed');
            this.validateEmail({ target: this.emailInput });
            isValid = false;
        }
        
        // Email uniqueness is already validated in real-time, so we just need to check
        // if the current button state allows proceeding
        criarContaDebug.log('Checking if action is "next":', action === 'next');
        if (action !== 'next') {
            criarContaDebug.log('Action is not "next", validation failed');
            isValid = false;
        }
        
        // Validate password if available
        if (this.passwordInput && this.passwordInput.value) {
            criarContaDebug.log('Password validation available');
            if (window.passwordValidation) {
                const passwordStrong = window.passwordValidation.checkPasswordStrength(this.passwordInput.value);
                const passwordsMatch = window.passwordValidation.validatePasswords();
                
                criarContaDebug.log('Password strong:', passwordStrong);
                criarContaDebug.log('Passwords match:', passwordsMatch);
                
                if (!passwordStrong || !passwordsMatch) {
                    criarContaDebug.log('Password validation failed');
                    isValid = false;
                }
            }
        } else {
            criarContaDebug.log('No password validation needed');
        }
        
        criarContaDebug.log('Final validation result:', isValid);
        
        if (isValid) {
            criarContaDebug.log('Proceeding to step 3');
            this.showStep(3);
        } else {
            criarContaDebug.log('Validation failed, showing browser validation messages');
            // Let browser handle validation messages
            this.fullNameInput.reportValidity();
            this.emailInput.reportValidity();
        }
    }

    /**
     * Handle Form Submission
     */
    handleFormSubmission(e) {
        // Validate all fields before submission
        let isValid = true;
        
        // Validate password requirements
        if (window.passwordValidation) {
            const passwordStrong = window.passwordValidation.checkPasswordStrength(this.passwordInput.value);
            const passwordsMatch = window.passwordValidation.validatePasswords();
            
            if (!passwordStrong || !passwordsMatch) {
                isValid = false;
            }
        }
        
        // Validate terms acceptance
        if (!this.termsCheckbox.checked) {
            isValid = false;
        }
        
        if (!isValid) {
            e.preventDefault();
            return false;
        }
        
        // Show loading state
        this.formLoading.classList.remove('hidden');
        
        // Form will be submitted by FormSubmissionHandler
        return true;
    }

    /**
     * Show specific step
     */
    showStep(stepNumber) {
        // Hide all steps
        [this.step1, this.step2, this.step3].forEach(step => {
            if (step) {
                step.classList.add('hidden');
                step.classList.remove('opacity-100');
                step.classList.add('opacity-0');
            }
        });
        
        // Show target step with animation
        const targetStep = stepNumber === 1 ? this.step1 : 
                          stepNumber === 2 ? this.step2 : this.step3;
        
        if (targetStep) {
            targetStep.classList.remove('hidden');
            setTimeout(() => {
                targetStep.classList.remove('opacity-0');
                targetStep.classList.add('opacity-100');
            }, 50);
        }
        
        this.currentStep = stepNumber;
        this.updateStepIndicators(stepNumber);
    }

    /**
     * Update step indicators and progress bars
     */
    updateStepIndicators(currentStep) {
        // Reset all indicators
        [this.step1Indicator, this.step2Indicator, this.step3Indicator].forEach((indicator, index) => {
            if (indicator) {
                if (index + 1 < currentStep) {
                    // Completed step
                    indicator.className = 'w-8 h-8 rounded-full bg-green-500 flex items-center justify-center text-white font-medium transition-all duration-300';
                    indicator.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg>';
                } else if (index + 1 === currentStep) {
                    // Current step
                    indicator.className = 'w-8 h-8 rounded-full bg-[#eee651] flex items-center justify-center text-[#333333] font-medium transition-all duration-300';
                    indicator.textContent = index + 1;
                } else {
                    // Future step
                    indicator.className = 'w-8 h-8 rounded-full bg-gray-200 flex items-center justify-center text-gray-500 font-medium transition-all duration-300';
                    indicator.textContent = index + 1;
                }
            }
        });
        
        // Update progress bars
        if (this.progress12) {
            this.progress12.style.width = currentStep > 1 ? '100%' : '0%';
        }
        if (this.progress23) {
            this.progress23.style.width = currentStep > 2 ? '100%' : '0%';
        }
    }

    /**
     * Initialize custom checkbox handling
     */
    initializeCustomCheckbox() {
        if (!this.termsCheckbox || !this.checkmarkSvg || !this.checkboxBackground) {
            return;
        }
        
        // Set initial state
        this.updateCheckboxAppearance(false);
    }

    /**
     * Handle terms checkbox change
     */
    handleTermsChange(e) {
        this.updateCheckboxAppearance(e.target.checked);
    }

    /**
     * Update checkbox visual appearance
     */
    updateCheckboxAppearance(isChecked) {
        if (!this.checkmarkSvg || !this.checkboxBackground) {
            return;
        }
        
        if (isChecked) {
            this.checkmarkSvg.style.opacity = '1';
            // Keep background white, just show the checkmark
            this.checkboxBackground.style.backgroundColor = 'white';
            this.checkboxBackground.style.borderColor = '#333333';
        } else {
            this.checkmarkSvg.style.opacity = '0';
            this.checkboxBackground.style.backgroundColor = 'white';
            this.checkboxBackground.style.borderColor = '#D1D5DB';
        }
    }

    /**
     * Show CPF error message
     */
    showCPFError(message) {
        this.cpfMessage.textContent = message;
        this.cpfMessage.className = 'mt-1 text-sm text-red-500';
        this.cpfStatus.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5 text-red-500" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>';
        this.cpfStatus.classList.remove('hidden');
    }

    /**
     * Clear CPF status
     */
    clearCPFStatus() {
        this.cpfMessage.textContent = '';
        this.cpfMessage.className = 'mt-1 text-sm';
        this.cpfStatus.classList.add('hidden');
    }

    /**
     * Reset button state
     */
    resetButtonState() {
        const btnText = this.btnStep1.querySelector('span');
        btnText.textContent = 'Próximo';
        this.btnStep1.removeAttribute('data-action');
    }

    /**
     * Add hidden input field
     */
    addHiddenInput(name, value) {
        // Remove existing field if it exists
        const existing = this.form.querySelector(`input[name="${name}"]`);
        if (existing) {
            existing.remove();
        }
        
        // Add new hidden field
        const hiddenInput = document.createElement('input');
        hiddenInput.type = 'hidden';
        hiddenInput.name = name;
        hiddenInput.value = value;
        this.form.appendChild(hiddenInput);
    }

    /**
     * Show loading state
     */
    showLoading(element, isLoading) {
        if (isLoading) {
            this.formLoading.classList.remove('hidden');
        } else {
            this.formLoading.classList.add('hidden');
        }
    }
}

// Initialize when DOM is loaded
document.addEventListener('DOMContentLoaded', function() {
    criarContaDebug.log('DOMContentLoaded event fired');
    criarContaDebug.log('Creating new CriarContaWizard instance');
    new CriarContaWizard();
    criarContaDebug.log('CriarContaWizard instance created');
});

// Make available globally for debugging
window.CriarContaWizard = CriarContaWizard; 