// Progress Tracking Module
export class ProgressTracker {
    constructor() {
        this.progressBar = document.getElementById('progress-bar');
        this.progressPercentage = document.getElementById('progress-percentage');
        this.totalQuestions = parseInt(document.getElementById('total-questions').value);
        this.currentQuestion = parseInt(document.getElementById('current-question').value);
        this.isLastQuestion = document.getElementById('is-last-question').value === 'true';
    }

    // Update progress bar and percentage
    updateProgress() {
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