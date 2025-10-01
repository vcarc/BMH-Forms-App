/**
 * ResponseToggle Component
 * Handles toggle functionality for showing/hiding individual responses in form results
 * Used across all form result templates
 */
export class ResponseToggle {
    constructor(options = {}) {
        this.toggleButtonId = options.toggleButtonId || 'toggleResponses';
        this.contentId = options.contentId || 'responsesContent';
        this.iconId = options.iconId || 'toggleIcon';
        this.showText = options.showText || 'Ver respostas individuais';
        this.hideText = options.hideText || 'Ocultar respostas individuais';
        
        this.init();
    }
    
    init() {
        // Wait for DOM to be ready
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', () => this.setupToggle());
        } else {
            this.setupToggle();
        }
    }
    
    setupToggle() {
        const toggleButton = document.getElementById(this.toggleButtonId);
        const responsesContent = document.getElementById(this.contentId);
        const toggleIcon = document.getElementById(this.iconId);
        
        // Exit if required elements are not found
        if (!toggleButton || !responsesContent || !toggleIcon) {
            console.warn('ResponseToggle: Required elements not found', {
                toggleButton: !!toggleButton,
                responsesContent: !!responsesContent,
                toggleIcon: !!toggleIcon
            });
            return;
        }
        
        toggleButton.addEventListener('click', () => {
            responsesContent.classList.toggle('hidden');
            toggleIcon.classList.toggle('rotate-180');
            
            const buttonText = toggleButton.querySelector('span');
            if (buttonText) {
                if (responsesContent.classList.contains('hidden')) {
                    buttonText.textContent = this.showText;
                } else {
                    buttonText.textContent = this.hideText;
                }
            }
        });
    }
}

// Auto-initialize with default settings if elements exist
export function autoInitResponseToggle(options = {}) {
    return new ResponseToggle(options);
}

// Default export for easier importing
export default ResponseToggle; 