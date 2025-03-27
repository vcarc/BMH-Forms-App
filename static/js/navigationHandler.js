// Navigation Handler Module
export class NavigationHandler {
    constructor(formStateManager, progressTracker) {
        this.form = document.getElementById('question-form');
        this.backButton = document.getElementById('back-button');
        this.nextButton = document.getElementById('next-button');
        this.formStateManager = formStateManager;
        this.progressTracker = progressTracker;
        
        this.setupEventListeners();
    }

    setupEventListeners() {
        if (this.form) {
            this.form.addEventListener('submit', (e) => this.handleFormSubmit(e));
        }

        if (this.backButton) {
            this.backButton.addEventListener('click', (e) => this.handleBackNavigation(e));
        }

        // Setup radio button change listeners
        const radioButtons = document.querySelectorAll('input[type="radio"][name="answer"]');
        radioButtons.forEach(radio => {
            radio.addEventListener('change', () => this.handleRadioChange(radio));
        });
    }

    handleFormSubmit(e) {
        const selectedAnswer = document.querySelector('input[name="answer"]:checked');
        
        if (!selectedAnswer) {
            e.preventDefault();
            // You can emit an event here for the flash message system to handle
            const event = new CustomEvent('showFlashMessage', {
                detail: {
                    message: 'Por favor, selecione uma resposta.',
                    category: 'error'
                }
            });
            document.dispatchEvent(event);
            return false;
        }

        // Save answer before form submission
        const currentQuestion = this.progressTracker.getCurrentQuestion();
        this.formStateManager.saveAnswer(currentQuestion, selectedAnswer.value);
        
        return true;
    }

    handleBackNavigation(e) {
        // If it's not a link (a element), prevent default
        if (!(e.target instanceof HTMLAnchorElement)) {
            e.preventDefault();
            window.history.back();
        }
    }

    handleRadioChange(radio) {
        const currentQuestion = this.progressTracker.getCurrentQuestion();
        this.formStateManager.saveAnswer(currentQuestion, radio.value);
        
        // Enable next button if it was disabled
        if (this.nextButton) {
            this.nextButton.disabled = false;
        }
    }

    // Update button states based on current progress
    updateNavigationState() {
        if (this.progressTracker.isLastQuestionCheck()) {
            if (this.nextButton) {
                this.nextButton.textContent = 'Finalizar';
            }
        }
    }
} 