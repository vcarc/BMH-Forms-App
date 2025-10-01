/**
 * Navigation Component - Handles form navigation only
 * Updated for session-based navigation with clean URLs
 * Extracted from NavigationHandler.js to follow single responsibility principle
 */

export class NavigationComponent {
    constructor() {
        this.form = document.getElementById('question-form');
        this.backButton = document.getElementById('back-button');
        this.nextButton = document.getElementById('next-button');
        
        this.setupEventListeners();
    }

    setupEventListeners() {
        if (this.form) {
            this.form.addEventListener('submit', (e) => this.handleFormSubmit(e));
        }

        if (this.backButton) {
            this.backButton.addEventListener('click', (e) => this.handleBackNavigation(e));
        }
    }

    handleFormSubmit(e) {
        console.log('NavigationComponent: Form submission intercepted');
        e.preventDefault();
        
        // Debug: Check all answer inputs
        const allAnswerInputs = document.querySelectorAll('input[name="answer"]');
        console.log('NavigationComponent: Found answer inputs:', allAnswerInputs.length);
        allAnswerInputs.forEach((input, index) => {
            console.log(`NavigationComponent: Input ${index}: value=${input.value}, checked=${input.checked}`);
        });
        
        const selectedAnswer = document.querySelector('input[name="answer"]:checked');
        console.log('NavigationComponent: Selected answer element:', selectedAnswer);
        console.log('NavigationComponent: Selected answer value:', selectedAnswer?.value);
        
        // Let server handle validation - always emit the event
        console.log('NavigationComponent: Emitting formSubmit event with answer:', selectedAnswer?.value || null);
        
        // Emit event for other components to handle
        const event = new CustomEvent('formSubmit', {
            detail: {
                answer: selectedAnswer?.value || null,
                questionId: parseInt(document.getElementById('current-question').value)
            }
        });
        document.dispatchEvent(event);
        
        return false;
    }

    handleBackNavigation(e) {
        e.preventDefault();
        
        const currentQuestion = parseInt(document.getElementById('current-question').value);
        const isIntro = this.backButton.getAttribute('data-is-intro') === 'true';
        
        if (isIntro || currentQuestion <= 1) {
            // Navigate to intro using SPA
            this.navigateToIntro();
        } else {
            // Navigate to previous question using SPA
            const event = new CustomEvent('navigateToQuestion', {
                detail: { questionNumber: currentQuestion - 1 }
            });
            document.dispatchEvent(event);
        }
    }

    navigateToIntro() {
        const formName = document.querySelector('meta[name="form-name"]')?.content;
        const token = document.querySelector('meta[name="token"]')?.content;
        const prof = document.querySelector('meta[name="professional-id"]')?.content;
        
        // Always use URL parameters for security - include show_intro=true for voltar button
        const newUrl = `/${formName}/intro?token=${token}&prof=${prof}&show_intro=true`;
        window.history.pushState({}, '', newUrl);
        
        // Emit event for intro loading
        const event = new CustomEvent('loadIntro', {
            detail: { formName }
        });
        document.dispatchEvent(event);
    }

    navigateToQuestion(questionNumber) {
        const formName = document.querySelector('meta[name="form-name"]')?.content;
        const token = document.querySelector('meta[name="token"]')?.content;
        const prof = document.querySelector('meta[name="professional-id"]')?.content;
        
        // Always use URL parameters for security
        const newUrl = `/${formName}/question/${questionNumber}?token=${token}&prof=${prof}`;
        window.history.pushState({}, '', newUrl);
        
        // Emit event for content loading
        const event = new CustomEvent('loadQuestion', {
            detail: { questionNumber }
        });
        document.dispatchEvent(event);
    }



    updateButtonText(isLastQuestion) {
        if (this.nextButton) {
            this.nextButton.textContent = isLastQuestion ? 'Finalizar' : 'Próxima Questão';
        }
    }
} 