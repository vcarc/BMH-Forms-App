/**
 * PasswordToggle Component
 * 
 * This component handles the toggling of password visibility in forms.
 * It looks for elements with the class 'password-toggle-btn' and attaches
 * event listeners to toggle the visibility of adjacent password fields.
 */
class PasswordToggle {
    constructor() {
        this.toggleButtons = [];
        this.init();
    }

    init() {
        // Wait for DOM to be ready
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', () => this.setupToggleButtons());
        } else {
            this.setupToggleButtons();
        }
    }

    setupToggleButtons() {
        // Find all password toggle buttons
        this.toggleButtons = document.querySelectorAll('.password-toggle-btn');
        
        // Add click event listener to each button
        this.toggleButtons.forEach((button) => {
            this.initializeButton(button);
            button.addEventListener('click', (event) => this.handleToggle(event));
        });
    }

    initializeButton(button) {
        // Set default state: hidden password & crossed-out eye icon
        button.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21" /></svg>';
    }

    handleToggle(event) {
        const button = event.currentTarget;
        
        // Find the associated password input
        const passwordInput = button.closest('.password-field-container').querySelector('input[type="password"], input[type="text"]');
        
        if (passwordInput) {
            // Toggle password visibility
            const isPasswordHidden = passwordInput.getAttribute('type') === 'password';
            passwordInput.setAttribute('type', isPasswordHidden ? 'text' : 'password');
            
            // Swap the icon accordingly
            button.innerHTML = isPasswordHidden ? 
                // Open eye icon (visible password)
                '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" /><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" /></svg>' 
                :
                // Crossed-out eye icon (hidden password)
                '<svg xmlns="http://www.w3.org/2000/svg" class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21" /></svg>';
        }
    }
}

// Make the class available globally
window.PasswordToggle = PasswordToggle;

// Auto-initialize the component
new PasswordToggle(); 