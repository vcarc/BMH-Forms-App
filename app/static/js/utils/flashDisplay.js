// Flash Display Utility - Simple utility for displaying flash messages
// Works alongside existing FlashMessages system during migration
export class FlashDisplay {
    /**
     * Display a flash message in the standard container
     * @param {string} message - The message to display
     * @param {string} category - The message category (error, success, info, warning)
     */
    static show(message, category = 'info') {
        // Find the flash messages container in base.html structure
        let container = document.querySelector('.relative[style*="z-index: 30"]');
        if (!container) {
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('FlashDisplay: Flash messages container not found');
            return;
        }
        
        // Clear any existing flash messages before showing new one
        this.clear();
        
        // Ensure animation styles are available
        this.ensureAnimationStyles();
        
        // Create message wrapper (same structure as Flask flash messages)
        const messageWrapper = document.createElement('div');
        messageWrapper.className = 'absolute w-full sm:w-auto sm:max-w-7xl px-4 sm:mx-auto';
        messageWrapper.style.top = '110px';
        messageWrapper.style.left = '50%';
        messageWrapper.style.transform = 'translateX(-50%)';
        
        // Create message element with same styling as Flask flash messages
        const messageDiv = document.createElement('div');
        messageDiv.className = `flash-message px-4 py-3 rounded-lg text-sm border shadow-md sm:whitespace-nowrap overflow-hidden text-ellipsis`;
        
        // Apply category-specific styling
        if (category === 'success') {
            messageDiv.className += ' bg-green-100 text-green-700 border-green-200';
        } else if (category === 'warning') {
            messageDiv.className += ' bg-yellow-100 text-yellow-700 border-yellow-200';
        } else if (category === 'info') {
            messageDiv.className += ' bg-blue-100 text-blue-700 border-blue-200';
        } else {
            messageDiv.className += ' bg-red-100 text-red-700 border-red-200';
        }
        
        messageDiv.textContent = message;
        
        // Add to container
        messageWrapper.appendChild(messageDiv);
        container.appendChild(messageWrapper);
        
        // Apply fade in animation
        messageDiv.style.animation = 'fadeIn 0.3s ease-out forwards';
        
        // Set up fade out after 5 seconds
        setTimeout(() => {
            messageDiv.style.animation = 'fadeOut 0.5s ease-out forwards';
            // Remove the message container after animation completes
            setTimeout(() => {
                if (messageWrapper.parentNode) {
                    messageWrapper.parentNode.removeChild(messageWrapper);
                }
            }, 500);
        }, 5000);
        
        // console.log(`FlashDisplay: Showed ${category} message: ${message}`);
    }
    
    /**
     * Clear all flash messages from the container
     */
    static clear() {
        const container = document.querySelector('.relative[style*="z-index: 30"]');
        if (container) {
            container.innerHTML = '';
            // console.log('FlashDisplay: Cleared all messages');
        }
    }
    
    /**
     * Check if the flash container exists
     * @returns {boolean}
     */
    static isAvailable() {
        return !!document.querySelector('.relative[style*="z-index: 30"]');
    }
    
    /**
     * Ensure animation styles are available in the document
     */
    static ensureAnimationStyles() {
        // Add animation keyframes for flash messages if they don't exist
        if (!document.getElementById('flash-animation-style')) {
            const animStyle = document.createElement('style');
            animStyle.id = 'flash-animation-style';
            animStyle.textContent = `
                @keyframes fadeIn {
                    from { opacity: 0; transform: translateY(-10px); }
                    to { opacity: 1; transform: translateY(0); }
                }
                @keyframes fadeOut {
                    from { opacity: 1; transform: translateY(0); }
                    to { opacity: 0; transform: translateY(-10px); }
                }
            `;
            document.head.appendChild(animStyle);
        }
    }
} 