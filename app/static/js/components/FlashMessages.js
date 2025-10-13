// Flash Messages Module
export class FlashMessages {
    constructor() {
        // // console.log('DEBUG: FlashMessages constructor called');
        
        // Check if FlashMessages is already initialized on this page
        if (window.flashMessagesInstance) {
            // // console.log('DEBUG: FlashMessages already initialized, returning existing instance');
            return window.flashMessagesInstance;
        }
        
        // // console.log('DEBUG: FlashMessages initializing new instance');
        
        this.flashContainer = document.getElementById('flash-messages');
        this.errorContainer = document.getElementById('error-message-container');
        
        // // console.log('DEBUG: FlashMessages - flashContainer found:', !!this.flashContainer);
        // // console.log('DEBUG: FlashMessages - errorContainer found:', !!this.errorContainer);
        
        this.setupAnimationStyles();
        this.currentErrorMessage = null; // Track current error message
        this.errorTimeout = null; // Track error timeout
        
        // Track recent messages to prevent duplicates
        this.recentMessages = new Set();
        this.messageHistory = [];
        this.maxHistorySize = 10;
        
        // Store instance globally to prevent duplicates
        window.flashMessagesInstance = this;
        
        // Clear any existing Flask flash messages to prevent duplication
        this.clearFlaskFlashMessages();
        
        // // console.log('DEBUG: FlashMessages constructor completed');
    }

    setupAnimationStyles() {
        // Only add animation styles if they don't exist and we're not on a page with base.html
        if (!document.getElementById('flash-animation-style') && !document.querySelector('body[data-base-template]')) {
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

    // Clear Flask flash messages to prevent duplication with JS messages
    clearFlaskFlashMessages() {
        // // console.log('DEBUG: FlashMessages.clearFlaskFlashMessages called');
        if (this.flashContainer) {
            const flaskMessages = this.flashContainer.querySelectorAll('.flash-message');
            // // console.log(`DEBUG: FlashMessages.clearFlaskFlashMessages - Found ${flaskMessages.length} Flask flash messages`);
            flaskMessages.forEach((msg, index) => {
                // Store the message content to prevent showing it again via JS
                const messageText = msg.textContent.trim();
                // // console.log(`DEBUG: FlashMessages.clearFlaskFlashMessages - Removing message ${index + 1}:`, messageText);
                this.recentMessages.add(messageText);
                msg.remove();
            });
        } else {
            // // console.log('DEBUG: FlashMessages.clearFlaskFlashMessages - No flashContainer found');
        }
    }

    // Check if message is a duplicate
    isDuplicate(message, category = 'info') {
        const messageKey = `${category}:${message}`;
        return this.recentMessages.has(messageKey);
    }

    // Add message to recent history
    addToHistory(message, category = 'info') {
        const messageKey = `${category}:${message}`;
        this.recentMessages.add(messageKey);
        this.messageHistory.push(messageKey);
        
        // Keep only recent messages
        if (this.messageHistory.length > this.maxHistorySize) {
            const oldest = this.messageHistory.shift();
            this.recentMessages.delete(oldest);
        }
        
        // Clear recent messages after 10 seconds
        setTimeout(() => {
            this.recentMessages.delete(messageKey);
        }, 10000);
    }

    handleFlashMessages() {
        // // console.log('DEBUG: FlashMessages.handleFlashMessages called');
        if (this.flashContainer && this.flashContainer.children.length > 0) {
            // // console.log(`DEBUG: FlashMessages.handleFlashMessages - Found ${this.flashContainer.children.length} flash messages in container`);
            Array.from(this.flashContainer.children).forEach((flash, index) => {
                // // console.log(`DEBUG: FlashMessages.handleFlashMessages - Processing flash message ${index + 1}:`, flash.textContent.trim());
                // Only setup fade-out if the element doesn't already have one
                if (!flash.dataset.fadeOutTimer) {
                    // // console.log(`DEBUG: FlashMessages.handleFlashMessages - Setting up fade-out for flash message ${index + 1}`);
                    this.setupFadeOut(flash);
                } else {
                    // // console.log(`DEBUG: FlashMessages.handleFlashMessages - Flash message ${index + 1} already has fade-out timer, skipping`);
                }
            });
        } else {
            // // console.log('DEBUG: FlashMessages.handleFlashMessages - No flash container or no flash messages found');
        }
    }

    setupFadeOut(element, isError = false) {
        // // console.log(`DEBUG: FlashMessages.setupFadeOut called for element:`, element.textContent.trim());
        
        // Check if element already has a fade-out timer to prevent duplicates
        if (element.dataset.fadeOutTimer) {
            // // console.log('DEBUG: FlashMessages.setupFadeOut - Element already has fade-out timer, skipping');
            return;
        }
        
        // // console.log('DEBUG: FlashMessages.setupFadeOut - Setting up fade-out timer');
        
        const timeoutId = setTimeout(() => {
            // // console.log('DEBUG: FlashMessages.setupFadeOut - Starting fade-out animation');
            element.style.animation = 'fadeOut 0.5s ease-out forwards';
            // Remove the message after animation completes
            setTimeout(() => {
                // // console.log('DEBUG: FlashMessages.setupFadeOut - Removing element after animation');
                if (isError && this.errorContainer && this.errorContainer.contains(element)) {
                    this.errorContainer.removeChild(element);
                    if (this.currentErrorMessage === element) {
                        this.currentErrorMessage = null;
                    }
                } else if (!isError && this.flashContainer && this.flashContainer.contains(element)) {
                    this.flashContainer.removeChild(element);
                }
            }, 500);
        }, 5000);

        // Mark element as having a fade-out timer
        element.dataset.fadeOutTimer = 'true';
        // // console.log('DEBUG: FlashMessages.setupFadeOut - Marked element with fade-out timer');

        if (isError) {
            this.errorTimeout = timeoutId;
        }
    }

    // Method to add new flash messages programmatically
    addFlashMessage(message, category = 'info') {
        // For error messages, always show them (don't check for duplicates)
        if (category === 'error') {
            // If we have any error message showing, remove it first
            if (this.currentErrorMessage) {
                clearTimeout(this.errorTimeout);
                if (this.errorContainer.contains(this.currentErrorMessage)) {
                    this.errorContainer.removeChild(this.currentErrorMessage);
                }
            }
        } else {
            // For non-error messages, check for duplicates
            if (this.isDuplicate(message, category)) {
                return;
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
        
        // Set z-index for error messages to appear below header
        if (category === 'error') {
            messageDiv.style.zIndex = '10';
        }
        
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
        
        // Add to history to prevent duplicates
        this.addToHistory(message, category);
    }
    
    // Handle JSON responses from AJAX endpoints
    handleAjaxResponse(response) {
        if (response.message) {
            this.addFlashMessage(response.message, response.category || 'info');
        }
        if (response.error) {
            this.addFlashMessage(response.error, 'error');
        }
    }
    
    // Static method to clear global instance (useful for testing or page transitions)
    static clearInstance() {
        if (window.flashMessagesInstance) {
            if (window.flashMessagesInstance.errorTimeout) {
                clearTimeout(window.flashMessagesInstance.errorTimeout);
            }
            window.flashMessagesInstance = null;
        }
    }
}

// Export for global access
window.FlashMessages = FlashMessages;

// Export for module systems if available
if (typeof module !== 'undefined' && module.exports) {
    module.exports = FlashMessages;
} 