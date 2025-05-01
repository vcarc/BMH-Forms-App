// Flash Messages Module
export class FlashMessages {
    constructor() {
        this.flashContainer = document.getElementById('flash-messages');
        this.errorContainer = document.getElementById('error-message-container');
        this.setupAnimationStyles();
        this.currentErrorMessage = null; // Track current error message
        this.errorTimeout = null; // Track error timeout
    }

    setupAnimationStyles() {
        if (!document.getElementById('flash-animation-style')) {
            const animStyle = document.createElement('style');
            animStyle.id = 'flash-animation-style';
            animStyle.textContent = `
                @keyframes fadeOut {
                    from { opacity: 1; transform: translateY(0); }
                    to { opacity: 0; transform: translateY(-10px); }
                }
                @keyframes slideIn {
                    from { opacity: 0; transform: translateY(-10px); }
                    to { opacity: 1; transform: translateY(0); }
                }
            `;
            document.head.appendChild(animStyle);
        }
    }

    handleFlashMessages() {
        if (this.flashContainer && this.flashContainer.children.length > 0) {
            Array.from(this.flashContainer.children).forEach(flash => {
                this.setupFadeOut(flash);
            });
        }
    }

    setupFadeOut(element, isError = false) {
        const timeoutId = setTimeout(() => {
            element.style.animation = 'fadeOut 0.5s ease-out forwards';
            // Remove the message after animation completes
            setTimeout(() => {
                if (isError && this.errorContainer.contains(element)) {
                    this.errorContainer.removeChild(element);
                    if (this.currentErrorMessage === element) {
                        this.currentErrorMessage = null;
                    }
                } else if (!isError && this.flashContainer.contains(element)) {
                    this.flashContainer.removeChild(element);
                }
            }, 500);
        }, 5000);

        if (isError) {
            this.errorTimeout = timeoutId;
        }
    }

    // Method to add new flash messages programmatically
    addFlashMessage(message, category = 'info') {
        // For error messages, check if we already have one showing
        if (category === 'error') {
            // If we have the same error message already showing, don't add a new one
            if (this.currentErrorMessage && this.currentErrorMessage.textContent === message) {
                return;
            }
            
            // If we have any error message showing, remove it first
            if (this.currentErrorMessage) {
                clearTimeout(this.errorTimeout);
                if (this.errorContainer.contains(this.currentErrorMessage)) {
                    this.errorContainer.removeChild(this.currentErrorMessage);
                }
            }
        }

        const messageDiv = document.createElement('div');
        messageDiv.className = `mb-4 px-4 py-3 rounded-lg text-sm border shadow-md ${
            category === 'error' ? 'bg-red-100 text-red-700 border-red-200' : 
            category === 'success' ? 'bg-green-100 text-green-700 border-green-200' :
            category === 'warning' ? 'bg-yellow-100 text-yellow-700 border-yellow-200' :
            'bg-blue-100 text-blue-700 border-blue-200'
        }`;
        messageDiv.textContent = message;
        
        // Add to appropriate container based on category
        if (category === 'error' && this.errorContainer) {
            messageDiv.style.animation = 'slideIn 0.3s ease-out forwards';
            this.errorContainer.appendChild(messageDiv);
            this.currentErrorMessage = messageDiv;
            this.setupFadeOut(messageDiv, true);
        } else if (this.flashContainer) {
            this.flashContainer.appendChild(messageDiv);
            this.setupFadeOut(messageDiv, false);
        }
    }
} 