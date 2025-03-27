// Form State Management Module
export class FormStateManager {
    constructor(formName, token = '', prof = '') {
        this.formSessionId = `${formName}_${token || ''}${prof || ''}`;
        this.answers = this.loadStoredAnswers();
    }

    // Load all stored answers from localStorage
    loadStoredAnswers() {
        try {
            const storedAnswers = localStorage.getItem(`${this.formSessionId}_answers`);
            if (storedAnswers) {
                return JSON.parse(storedAnswers);
            }
        } catch (error) {
            console.error('Error loading answers from localStorage:', error);
        }
        return {};
    }

    // Save answer to localStorage
    saveAnswer(questionId, answer) {
        try {
            this.answers[questionId] = answer;
            localStorage.setItem(`${this.formSessionId}_answers`, JSON.stringify(this.answers));
            console.log(`Answer for question ${questionId} saved to localStorage`);
            
            // Sync with server
            this.syncAnswersWithServer();
        } catch (error) {
            console.error('Error saving answer:', error);
        }
    }

    // Sync answers with server
    async syncAnswersWithServer() {
        try {
            const response = await fetch('/sync_answers', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    formSessionId: this.formSessionId,
                    answers: this.answers
                })
            });

            if (!response.ok) {
                throw new Error('Network response was not ok');
            }

            const data = await response.json();
            console.log('Answers synced with server:', data);
        } catch (error) {
            console.error('Error syncing answers with server:', error);
        }
    }

    // Get a specific answer
    getAnswer(questionId) {
        return this.answers[questionId];
    }

    // Clear all stored answers
    clearAnswers() {
        localStorage.removeItem(`${this.formSessionId}_answers`);
        this.answers = {};
    }
} 