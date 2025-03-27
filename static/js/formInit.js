// Form Initialization Module
import { FlashMessages } from './flashMessages.js';
import { FormStateManager } from './formStateManager.js';
import { ProgressTracker } from './progressTracker.js';
import { NavigationHandler } from './navigationHandler.js';

export class FormInitializer {
    constructor() {
        // Get form parameters from URL
        const urlParams = new URLSearchParams(window.location.search);
        const token = urlParams.get('token');
        const prof = urlParams.get('prof');
        const formName = document.querySelector('meta[name="form-name"]')?.content;

        // Initialize all modules
        this.flashMessages = new FlashMessages();
        this.formStateManager = new FormStateManager(formName, token, prof);
        this.progressTracker = new ProgressTracker();
        this.navigationHandler = new NavigationHandler(this.formStateManager, this.progressTracker);

        // Setup event listeners
        this.setupEventListeners();
        
        // Initial setup
        this.initialize();
    }

    setupEventListeners() {
        // Listen for flash message events
        document.addEventListener('showFlashMessage', (event) => {
            this.flashMessages.addFlashMessage(event.detail.message, event.detail.category);
        });

        // Handle any existing flash messages
        this.flashMessages.handleFlashMessages();
    }

    initialize() {
        // Update progress display
        this.progressTracker.updateProgress();
        
        // Update navigation state
        this.navigationHandler.updateNavigationState();

        // Pre-fill any saved answers
        const currentQuestion = this.progressTracker.getCurrentQuestion();
        const savedAnswer = this.formStateManager.getAnswer(currentQuestion);
        
        if (savedAnswer) {
            const radio = document.querySelector(`input[name="answer"][value="${savedAnswer}"]`);
            if (radio) {
                radio.checked = true;
            }
        }
    }
} 