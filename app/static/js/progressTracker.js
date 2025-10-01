// Progress Tracking Module
export class ProgressTracker {
    constructor() {
        this.progressBar = document.getElementById('progress-bar');
        this.progressPercentage = document.getElementById('progress-percentage');
        
        // Safely get values with fallbacks
        const totalQuestionsElement = document.getElementById('total-questions');
        const currentQuestionElement = document.getElementById('current-question');
        const isLastQuestionElement = document.getElementById('is-last-question');
        
        this.totalQuestions = totalQuestionsElement ? parseInt(totalQuestionsElement.value) : 0;
        this.currentQuestion = currentQuestionElement ? parseInt(currentQuestionElement.value) : 0;
        this.isLastQuestion = isLastQuestionElement ? isLastQuestionElement.value === 'true' : false;
    }

    // Update progress bar and percentage
    updateProgress() {
        // Only update if we have valid data
        if (this.totalQuestions === 0) {
            return; // No progress to show
        }
        
        const percentage = this.isLastQuestion ? 99 : ((this.currentQuestion - 1) / this.totalQuestions * 100);
        
        if (this.progressBar) {
            this.progressBar.style.width = `${percentage}%`;
        }
        
        if (this.progressPercentage) {
            this.progressPercentage.textContent = `${Math.round(percentage)}%`;
        }
    }

    // Check if current question is the last one
    isLastQuestionCheck() {
        return this.isLastQuestion;
    }

    // Get current question number
    getCurrentQuestion() {
        return this.currentQuestion;
    }

    // Get total number of questions
    getTotalQuestions() {
        return this.totalQuestions;
    }

    // Calculate percentage complete
    getPercentageComplete() {
        return this.isLastQuestion ? 99 : Math.round(((this.currentQuestion - 1) / this.totalQuestions * 100));
    }
} 