/**
 * FormSPA Component - Main SPA Orchestrator
 * Updated for session-based navigation with clean URLs
 * Follows the established app architecture pattern (like DatabaseManager, DashboardManager)
 * Orchestrates all form SPA functionality
 */

import { NavigationComponent } from './NavigationComponent.js';
import { FlashMessages } from './FlashMessages.js';
import { FlashDisplay } from '../utils/flashDisplay.js';
import { ProgressTracker } from '../progressTracker.js';
import { FormHelpers } from '../utils/formHelpers.js';

const debugLog = window.debugLogger && window.debugLogger.log ? (...a) => window.debugLogger.log(...a) : () => {};

export class FormSPA {
    constructor() {
        this.config = {
            urls: {
                saveAnswer: null, // Will be set dynamically
                complete: null,   // Will be set dynamically
                loadQuestion: null, // Will be set dynamically
                loadIntro: null // Will be set dynamically
            }
        };
        
        this.components = {
            navigation: null,
            flashMessages: null,
            progress: null
        };
        
        this.state = {
            formName: null
        };
        
        this.init();
    }

    /**
     * Initialize all functionality
     */
    init() {
        try {
            this.initializeState();
            
            // Check if we're on a form page (not completion) with a completed form
            this.checkAndHandleCompletedForm();
            
            this.initializeComponents();
            this.initializeEventListeners();
            this.setupUrls();
            this.setupBrowserBackHandler();
            
            // Initialize page-specific components based on current URL
            this.initializePageSpecificComponents();
            
        } catch (error) {
            console.error('FormSPA: Initialization error:', error);
        }
    }

    /**
     * Check if form is completed (checks both token-specific and legacy name-based keys)
     * Token-specific check ensures different form instances (same form_name, different token) are handled correctly
     * Legacy name-based check maintains backward compatibility with patient flow
     * 
     * IMPORTANT: When token is provided, ONLY check token-specific key (don't fall back to name-based)
     * This prevents issues with self-evaluation where multiple form instances exist with same form_name
     * 
     * @param {string} formName - Name of the form
     * @param {string} token - Token for the current form instance (optional, for token-specific check)
     * @returns {boolean} - True if form is marked as completed
     */
    isFormCompleted(formName, token = null) {
        // If token is provided, ONLY check token-specific key (don't fall back to name-based)
        // This is critical for self-evaluation where multiple form instances exist
        if (token) {
            const tokenKey = `form_${formName}_${token}_completed`;
            return sessionStorage.getItem(tokenKey) === 'true';
        }
        
        // Only fall back to legacy name-based key if no token provided (patient flow with single form instance)
        const nameKey = `form_${formName}_completed`;
        return sessionStorage.getItem(nameKey) === 'true';
    }

    /**
     * Set form as completed (sets both token-specific and legacy name-based keys)
     * Token-specific key ensures different form instances are handled correctly
     * Legacy name-based key maintains backward compatibility with patient flow
     * 
     * @param {string} formName - Name of the form
     * @param {string} token - Token for the current form instance (optional, but recommended)
     */
    setFormCompleted(formName, token = null) {
        // Set token-specific key (new, more precise)
        if (token) {
            const tokenKey = `form_${formName}_${token}_completed`;
            sessionStorage.setItem(tokenKey, 'true');
        }
        
        // Also set legacy name-based key (for backward compatibility with patient flow)
        const nameKey = `form_${formName}_completed`;
        sessionStorage.setItem(nameKey, 'true');
    }

    /**
     * Check if form is completed and redirect if necessary
     * Uses sessionStorage for performance (no server call)
     */
    checkAndHandleCompletedForm() {
        const path = window.location.pathname;
        const isFormPage = path.includes('/intro') || path.includes('/question/');
        
        if (!isFormPage) return;
        
        const formName = this.state.formName;
        const token = document.querySelector('meta[name="token"]')?.content;
        const isCompleted = this.isFormCompleted(formName, token);
        
        if (isCompleted) {
            const prof = document.querySelector('meta[name="professional-id"]')?.content;
            
            debugLog('FormSPA: Form already completed, redirecting to completion page');
            window.location.href = `/${formName}/completion?token=${token}&prof=${prof}`;
        }
    }

    /**
     * Setup handler for browser back/forward button
     * Checks completion flag and redirects if needed (no server call)
     */
    setupBrowserBackHandler() {
        // Detect browser back/forward button press
        window.addEventListener('popstate', (event) => {
            const formName = this.state.formName;
            const token = document.querySelector('meta[name="token"]')?.content;
            const isCompleted = this.isFormCompleted(formName, token);
            
            if (isCompleted) {
                // Form is completed - redirect to completion page immediately
                const prof = document.querySelector('meta[name="professional-id"]')?.content;
                
                debugLog('FormSPA: Browser back on completed form, redirecting');
                window.location.href = `/${formName}/completion?token=${token}&prof=${prof}`;
            }
            // Otherwise let browser navigate normally
        });
        
        // Detect when page is loaded from browser cache (bfcache)
        window.addEventListener('pageshow', (event) => {
            if (event.persisted) {
                // Check completion flag again
                this.checkAndHandleCompletedForm();
            }
        });
    }

    /**
     * Initialize state from URL and meta tags
     * Updated for session-based navigation - no longer needs URL parameters
     */
    initializeState() {
        // Extract form name from URL path or meta tag
        const pathSegments = window.location.pathname.split('/');
        this.state.formName = pathSegments[1] || document.querySelector('meta[name="form-name"]')?.content;
        
    }

    /**
     * Initialize reusable components
     */
    initializeComponents() {
        // // console.log('DEBUG: FormSPA.initializeComponents - Starting component initialization');
        
        // Flash Messages
        // // console.log('DEBUG: FormSPA.initializeComponents - Creating FlashMessages instance');
        this.components.flashMessages = new FlashMessages();
        // // console.log('DEBUG: FormSPA.initializeComponents - Calling handleFlashMessages');
        this.components.flashMessages.handleFlashMessages();
        
        // Progress Tracker
        this.components.progress = new ProgressTracker();
        
        // Navigation Component
        this.components.navigation = new NavigationComponent();
        
        // // console.log('DEBUG: FormSPA.initializeComponents - All components initialized');
    }

    /**
     * Setup event listeners for component communication
     */
    initializeEventListeners() {
        // Handle form submission events from NavigationComponent
        document.addEventListener('formSubmit', (event) => {
            this.handleFormSubmit(event.detail);
        });

        // Handle navigation events from NavigationComponent
        document.addEventListener('navigateToQuestion', (event) => {
            this.handleNavigation(event.detail);
        });

        // Handle intro loading events
        document.addEventListener('loadIntro', (event) => {
            this.handleLoadIntro(event.detail);
        });

        // Handle question loading events
        document.addEventListener('loadQuestion', (event) => {
            this.handleLoadQuestion(event.detail);
        });

        // Handle flash message events
        document.addEventListener('showFlashMessage', (event) => {
            this.components.flashMessages.addFlashMessage(
                event.detail.message, 
                event.detail.category
            );
        });

    }

    /**
     * Setup dynamic URLs based on form name
     * Updated for clean URLs without parameters
     */
    setupUrls() {
        this.config.urls.saveAnswer = `/${this.state.formName}/save-answer`;
        this.config.urls.complete = `/${this.state.formName}/complete`;
        this.config.urls.loadQuestion = `/${this.state.formName}/question`;
        this.config.urls.loadIntro = `/${this.state.formName}/intro`;
    }

    /**
     * Initialize page-specific components based on current URL
     */
    initializePageSpecificComponents() {
        const path = window.location.pathname;
        
        if (path.includes('/intro')) {
            // We're on an intro page, initialize intro components
            this.initializeIntroEventListeners();
        } else if (path.includes('/question')) {
            // We're on a question page, initialize question components
            this.initializeQuestionComponents();
        } else if (path.includes('/completion')) {
            // We're on completion page - set flag to prevent back navigation
            const formName = this.state.formName;
            const token = document.querySelector('meta[name="token"]')?.content;
            this.setFormCompleted(formName, token);
            debugLog(`FormSPA: Set completion flag for ${formName} (on completion page)`);
        }
    }

    /**
     * Handle form submission
     */
    async handleFormSubmit(detail) {
        const { answer, questionId } = detail;
        const isLastQuestion = document.getElementById('is-last-question').value === 'true';
        
        try {
            // Save answer via AJAX
            const saved = await this.saveAnswer(questionId, answer);
            if (!saved) return;
            
            // Save to local state
            
            // Navigate to next question or complete form
            if (isLastQuestion) {
                await this.completeForm();
            } else {
                this.components.navigation.navigateToQuestion(questionId + 1);
            }
        } catch (error) {
            console.error('FormSPA: Form submission error:', error);
            this.showError('Erro ao processar formulário. Tente novamente.');
        }
    }

    /**
     * Handle navigation to different questions
     */
    handleNavigation(detail) {
        this.components.navigation.navigateToQuestion(detail.questionNumber);
    }

    /**
     * Handle loading question content
     */
    async handleLoadQuestion(detail) {
        try {
            await this.loadQuestion(detail.questionNumber);
        } catch (error) {
            console.error('FormSPA: Question loading error:', error);
            this.showError('Erro ao carregar questão. Tente novamente.');
        }
    }

    /**
     * Handle loading intro content
     */
    async handleLoadIntro(detail) {
        try {
            await this.loadIntro();
        } catch (error) {
            console.error('FormSPA: Intro loading error:', error);
            this.showError('Erro ao carregar página inicial. Tente novamente.');
        }
    }

    /**
     * Save answer to server
     * Updated to not send token/prof parameters - session handles authentication
     */
    async saveAnswer(questionId, answer) {
        try {
            // Get token and prof from meta tags for SPA navigation
            const token = document.querySelector('meta[name="token"]')?.content;
            const prof = document.querySelector('meta[name="professional-id"]')?.content;
            
            
            // Build URL with required parameters
            const url = token && prof 
                ? `${this.config.urls.saveAnswer}?token=${token}&prof=${prof}`
                : this.config.urls.saveAnswer;
                
            const response = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    question_id: questionId,
                    answer: parseInt(answer)
                })
            });
            
            if (!response.ok) {
                const error = await response.json();
                // Use FlashDisplay for server responses
                if (error.flash_message) {
                    FlashDisplay.show(error.flash_message, error.flash_category || 'error');
                } else {
                    FlashDisplay.show(error.error || 'Erro ao salvar resposta', 'error');
                }
                return false;
            }
            return true;
        } catch (error) {
            console.error('FormSPA: Save answer error:', error);
            FlashDisplay.show('Erro ao salvar resposta. Tente novamente.', 'error');
            return false;
        }
    }

    /**
     * Load question content via AJAX
     * Updated for clean URLs without parameters
     */
    async loadQuestion(questionNumber) {
        try {
            // Check if form is completed before making server call
            const formName = this.state.formName;
            const token = document.querySelector('meta[name="token"]')?.content;
            const isCompleted = this.isFormCompleted(formName, token);
            
            if (isCompleted) {
                // Redirect to completion page immediately (no server call)
                const prof = document.querySelector('meta[name="professional-id"]')?.content;
                
                debugLog('FormSPA: Form completed, redirecting instead of loading question');
                window.location.href = `/${formName}/completion?token=${token}&prof=${prof}`;
                return;
            }
            
            // Get token and prof from meta tags for SPA navigation
            const prof = document.querySelector('meta[name="professional-id"]')?.content;
            
            // Build URL with required parameters
            const url = token && prof 
                ? `${this.config.urls.loadQuestion}/${questionNumber}?token=${token}&prof=${prof}`
                : `${this.config.urls.loadQuestion}/${questionNumber}`;
                
            const response = await fetch(url);
            if (!response.ok) throw new Error('Failed to load question');
            
            // Check if server redirected to completion page (form is completed - shouldn't happen with flag check)
            if (response.url.includes('/completion')) {
                debugLog('FormSPA: Server redirected to completion, setting flag and following redirect');
                this.setFormCompleted(formName, token);
                window.location.href = response.url;
                return;
            }
            
            const html = await response.text();
            const parser = new DOMParser();
            const doc = parser.parseFromString(html, 'text/html');
            
            // Update question content
            this.updateQuestionContent(doc);
            
            // Update form state
            this.updateFormState(doc);
            
            // Update progress
            this.updateProgress(questionNumber);
            
            // Update navigation state
            this.updateNavigationState(doc);
            
        } catch (error) {
            throw error;
        }
    }

    /**
     * Load intro content via AJAX
     */
    async loadIntro() {
        try {
            // Check if form is completed before making server call
            const formName = this.state.formName;
            const token = document.querySelector('meta[name="token"]')?.content;
            const isCompleted = this.isFormCompleted(formName, token);
            
            if (isCompleted) {
                // Redirect to completion page immediately (no server call)
                const prof = document.querySelector('meta[name="professional-id"]')?.content;
                
                debugLog('FormSPA: Form completed, redirecting instead of loading intro');
                window.location.href = `/${formName}/completion?token=${token}&prof=${prof}`;
                return;
            }
            
            // Get token and prof from meta tags for SPA navigation
            const prof = document.querySelector('meta[name="professional-id"]')?.content;
            
            // Check if we're explicitly showing intro (voltar button)
            const urlParams = new URLSearchParams(window.location.search);
            const showIntro = urlParams.get('show_intro') === 'true';
            
            // Build URL with required parameters
            let url = token && prof 
                ? `${this.config.urls.loadIntro}?token=${token}&prof=${prof}&spa_navigation=true`
                : `${this.config.urls.loadIntro}?spa_navigation=true`;
                
            // Add show_intro parameter if present
            if (showIntro) {
                url += '&show_intro=true';
            }
                
            const response = await fetch(url, { method: 'GET' });
            if (!response.ok) throw new Error('Failed to load intro');
            
            // Check if server redirected to completion page (form is completed - shouldn't happen with flag check)
            if (response.url.includes('/completion')) {
                debugLog('FormSPA: Server redirected to completion, setting flag and following redirect');
                this.setFormCompleted(formName, token);
                window.location.href = response.url;
                return;
            }
            
            const html = await response.text();
            
            const parser = new DOMParser();
            const doc = parser.parseFromString(html, 'text/html');
            
            // Update intro content
            this.updateIntroContent(doc);
            
        } catch (error) {
            console.error('FormSPA: Load intro error:', error);
            throw error;
        }
    }

    /**
     * Update question content from loaded HTML
     */
    updateQuestionContent(doc) {
        // Get the main content container from the loaded question page
        const newContent = doc.querySelector('.py-16.px-4.flex-grow');
        const currentContent = document.querySelector('.py-16.px-4.flex-grow');
        
        if (newContent && currentContent) {
            const currentForm = currentContent.querySelector('#question-form');
            const newForm = newContent.querySelector('#question-form');
            if (currentForm && newForm) {
                // Keep the live navigation controls: replacing them restarts the
                // hovered background transition and produces a color flash.
                currentForm.querySelector('.question-container').innerHTML =
                    newForm.querySelector('.question-container').innerHTML;
                for (const selector of ['#total-questions', '#current-question',
                                        '#is-last-question', '[name="csrf_token"]']) {
                    const currentField = currentForm.querySelector(selector);
                    const newField = newForm.querySelector(selector);
                    if (currentField && newField) currentField.value = newField.value;
                }
                const currentBack = currentForm.querySelector('#back-button');
                const newBack = newForm.querySelector('#back-button');
                if (currentBack && newBack) {
                    currentBack.dataset.isIntro = newBack.dataset.isIntro;
                } else {
                    currentForm.querySelector('#back-button-container').innerHTML =
                        newForm.querySelector('#back-button-container').innerHTML;
                }
                currentContent.querySelector('#error-message-container').replaceChildren();
            } else {
                // Entering questions from the introduction needs the full view.
                currentContent.innerHTML = newContent.innerHTML;
            }
        }
        
        // Re-initialize question-specific components
        this.initializeQuestionComponents();
    }

    /**
     * Update intro content from loaded HTML
     */
    updateIntroContent(doc) {
        
        // Get the main content container from the loaded intro page
        const newContent = doc.querySelector('.py-16.px-4.flex-grow');
        const currentContent = document.querySelector('.py-16.px-4.flex-grow');
        
        
        // Debug: Check if the new content has the start button
        if (newContent) {
            const newStartButton = newContent.querySelector('#start-button');
            if (newStartButton) {
            }
        }
        
        if (newContent && currentContent) {
            // Replace the entire content area
            currentContent.innerHTML = newContent.innerHTML;
            
            // Debug: Check if start button exists after replacement
            const startButtonAfterReplace = document.getElementById('start-button');
        } else {
            console.error('FormSPA: Failed to find content containers for intro update');
        }
        
        // Update page title
        const newTitle = doc.querySelector('title');
        const currentTitle = document.querySelector('title');
        if (newTitle && currentTitle) {
            currentTitle.textContent = newTitle.textContent;
        }
        
        // Update any form-specific styling
        this.updateIntroStyling(doc);
        
        // Re-initialize intro-specific event listeners
        // Use setTimeout to ensure DOM is fully updated after innerHTML replacement
        setTimeout(() => {
            this.initializeIntroEventListeners();
        }, 10); // Increase timeout slightly
    }

    /**
     * Update intro styling from loaded HTML
     */
    updateIntroStyling(doc) {
        // Update CSS custom properties if they exist
        const newStyles = doc.querySelectorAll('style');
        const currentStyles = document.querySelectorAll('style');
        
        // Find and update the main styling
        newStyles.forEach((newStyle, index) => {
            if (index < currentStyles.length) {
                currentStyles[index].textContent = newStyle.textContent;
            }
        });
        
        // Update root CSS variables if they exist
        const root = document.documentElement;
        const newRoot = doc.documentElement;
        
        // Copy any CSS custom properties
        if (newRoot.style.getPropertyValue('--primary-color')) {
            root.style.setProperty('--primary-color', newRoot.style.getPropertyValue('--primary-color'));
        }
        if (newRoot.style.getPropertyValue('--primary-hover-color')) {
            root.style.setProperty('--primary-hover-color', newRoot.style.getPropertyValue('--primary-hover-color'));
        }
        if (newRoot.style.getPropertyValue('--primary-focus-color')) {
            root.style.setProperty('--primary-focus-color', newRoot.style.getPropertyValue('--primary-focus-color'));
        }
    }

    /**
     * Initialize intro-specific event listeners
     */
    initializeIntroEventListeners() {
        
        // Debug: Check what's actually in the DOM
        const allButtons = document.querySelectorAll('button');
        allButtons.forEach((btn, index) => {
        });
        
        // Add start button event listener
        const startButton = document.getElementById('start-button');
        
        if (startButton) {
            // Remove any existing listeners to avoid duplicates
            startButton.replaceWith(startButton.cloneNode(true));
            const newStartButton = document.getElementById('start-button');
            
            newStartButton.addEventListener('click', () => {
                // Navigate to first question using SPA
                const event = new CustomEvent('navigateToQuestion', {
                    detail: { questionNumber: 1 }
                });
                document.dispatchEvent(event);
            });
            newStartButton.disabled = false;
            
        } else {
            console.error('FormSPA: Start button not found!');
            // Debug: Check the actual content that was loaded
            const introScreen = document.getElementById('intro-screen');
            if (introScreen) {
            }
        }
    }

    /**
     * Initialize question-specific components
     */
    initializeQuestionComponents() {
        // Re-initialize form state
        this.updateFormState(document);
        
        // Re-initialize navigation component
        if (this.components.navigation) {
            // Use the new reinitialize method to properly update DOM references
            this.components.navigation.reinitialize();
        }
        
        // Update progress
        const currentQuestion = document.getElementById('current-question');
        if (currentQuestion) {
            this.updateProgress(parseInt(currentQuestion.value));
        }
        
        // Update navigation state
        this.updateNavigationState(document);
    }

    /**
     * Update form state from loaded HTML
     */
    updateFormState(doc) {
        // Update form fields
        this.updateField('#current-question', doc);
        this.updateField('#is-last-question', doc);
        
        // Update progress tracker
        const newCurrentQuestion = doc.querySelector('#current-question');
        if (newCurrentQuestion) {
            this.components.progress.currentQuestion = parseInt(newCurrentQuestion.value);
        }
        
        const newIsLastQuestion = doc.querySelector('#is-last-question');
        if (newIsLastQuestion) {
            this.components.progress.isLastQuestion = newIsLastQuestion.value === 'true';
        }
    }

    /**
     * Update progress display
     */
    updateProgress(questionNumber) {
        this.components.progress.updateProgress();
    }

    /**
     * Update navigation state
     */
    updateNavigationState(doc) {
        const newIsLastQuestion = doc.querySelector('#is-last-question');
        if (newIsLastQuestion) {
            const isLast = newIsLastQuestion.value === 'true';
            this.components.navigation.updateButtonText(isLast);
        }
    }

    /**
     * Complete the form
     * Updated to include token/prof parameters for validation
     */
    async completeForm() {
        try {
            
            // Get token and prof from meta tags for SPA navigation
            const token = document.querySelector('meta[name="token"]')?.content;
            const prof = document.querySelector('meta[name="professional-id"]')?.content;
            
            // Build URL with required parameters
            const url = token && prof 
                ? `${this.config.urls.complete}?token=${token}&prof=${prof}`
                : this.config.urls.complete;
                
            const response = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' }
            });
            
            
            if (response.ok) {
                const result = await response.json();
                
                if (result.success) {
                    // Set completion flag in sessionStorage for instant redirect on back button
                    const formName = this.state.formName;
                    const token = document.querySelector('meta[name="token"]')?.content;
                    this.setFormCompleted(formName, token);
                    debugLog(`FormSPA: Set completion flag for ${formName}`);
                    
                    // Use the redirect URL from the server response
                    const redirectUrl = result.redirect_url || `/${this.state.formName}/completion`;
                    window.location.href = redirectUrl;
                } else {
                    console.error('FormSPA: Server returned error:', result.error);
                    // Use FlashDisplay for server responses
                    if (result.flash_message) {
                        FlashDisplay.show(result.flash_message, result.flash_category || 'error');
                    } else {
                        FlashDisplay.show(result.error || 'Erro ao finalizar formulário', 'error');
                    }
                }
            } else {
                const error = await response.json();
                console.error('FormSPA: HTTP error response:', error);
                // Use FlashDisplay for server responses
                if (error.flash_message) {
                    FlashDisplay.show(error.flash_message, error.flash_category || 'error');
                } else {
                    FlashDisplay.show(error.error || 'Erro ao finalizar formulário', 'error');
                }
            }
        } catch (error) {
            console.error('FormSPA: Complete form error:', error);
            FlashDisplay.show('Erro ao finalizar formulário. Tente novamente.', 'error');
        }
    }

    /**
     * Helper methods
     */
    updateField(selector, doc) {
        const newField = doc.querySelector(selector);
        const currentField = document.querySelector(selector);
        if (newField && currentField) {
            currentField.value = newField.value;
        }
    }

    clearRadios() {
        document.querySelectorAll('input[name="answer"]').forEach(input => {
            input.checked = false;
        });
    }

    preselectAnswer(doc) {
        const newRadios = doc.querySelectorAll('input[name="answer"]');
        newRadios.forEach((newRadio, index) => {
            const currentRadio = document.querySelectorAll('input[name="answer"]')[index];
            if (newRadio.checked && currentRadio) {
                currentRadio.checked = true;
            }
        });
    }

    showError(message) {
        // Use FlashDisplay for error messages
        FlashDisplay.show(message, 'error');
    }
}