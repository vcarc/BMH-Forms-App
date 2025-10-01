/**
 * Password Validation Functionality
 * 
 * This script handles real-time password validation, including:
 * - Password requirements checking
 * - Password strength meter
 * - Password matching validation
 * - Dynamic UI updates
 */

document.addEventListener('DOMContentLoaded', function() {
    // Get password input elements
    const passwordInput = document.getElementById('password');
    const confirmPasswordInput = document.getElementById('confirm-password');
    
    // Get requirement elements
    const reqLength = document.getElementById('req-length');
    const reqUppercase = document.getElementById('req-uppercase');
    const reqLowercase = document.getElementById('req-lowercase');
    const reqNumber = document.getElementById('req-number');
    const reqSpecial = document.getElementById('req-special');
    
    // Get icon elements (to match inline approach)
    const iconLength = document.getElementById('icon-length');
    const iconUppercase = document.getElementById('icon-uppercase');
    const iconLowercase = document.getElementById('icon-lowercase');
    const iconNumber = document.getElementById('icon-number');
    const iconSpecial = document.getElementById('icon-special');
    
    // Get strength meter elements
    const strengthMeter = document.getElementById('password-strength-meter');
    const strengthText = document.getElementById('strength-text');
    
    // Get password match message element
    const passwordMatch = document.getElementById('password-match');

    // Function to update requirement status (matching inline style)
    function updateRequirement(reqElement, iconElement, isValid) {
        if (isValid) {
            reqElement.classList.remove('text-gray-600');
            reqElement.classList.add('text-green-600');
            iconElement.innerHTML = '<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" />';
        } else {
            reqElement.classList.remove('text-green-600');
            reqElement.classList.add('text-gray-600');
            iconElement.innerHTML = '<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />';
        }
    }

    // Function to update password strength meter (matching inline logic)
    function updateStrengthMeter(strength, password) {
        const maxStrength = 5;
        const percentage = (strength / maxStrength) * 100;
        
        // If password is empty, hide the strength meter
        if (!password || password.length === 0) {
            strengthMeter.style.width = '0%';
            strengthMeter.setAttribute('data-width', '0');
            strengthMeter.className = 'h-2 rounded-full bg-gray-300 transition-all duration-300';
            strengthText.className = 'ml-2 text-xs text-gray-500';
            strengthText.textContent = '';
            return false;
        }
        
        // Update data attribute and style
        strengthMeter.setAttribute('data-width', percentage);
        strengthMeter.style.width = percentage + '%';
        
        // Update color and text (matching inline thresholds)
        if (strength < 2) {
            strengthMeter.className = 'h-2 rounded-full bg-red-500 transition-all duration-300';
            strengthText.className = 'ml-2 text-xs text-red-500';
            strengthText.textContent = 'Fraca';
        } else if (strength < 4) {
            strengthMeter.className = 'h-2 rounded-full bg-yellow-500 transition-all duration-300';
            strengthText.className = 'ml-2 text-xs text-yellow-600';
            strengthText.textContent = 'Média';
        } else {
            strengthMeter.className = 'h-2 rounded-full bg-green-500 transition-all duration-300';
            strengthText.className = 'ml-2 text-xs text-green-600';
            strengthText.textContent = 'Forte';
        }
        
        return strength === maxStrength;
    }

    // Function to check password requirements (matching inline logic)
    function checkPasswordStrength(password) {
        let strength = 0;
        
        // Reset all requirements to gray initially
        [reqLength, reqUppercase, reqLowercase, reqNumber, reqSpecial].forEach(req => {
            if (req) {
                req.classList.remove('text-green-600');
                req.classList.add('text-gray-600');
            }
        });
        
        [iconLength, iconUppercase, iconLowercase, iconNumber, iconSpecial].forEach(icon => {
            if (icon) {
                icon.innerHTML = '<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />';
            }
        });
        
        // If password is empty, update strength meter to show no content and return
        if (!password || password.length === 0) {
            if (strengthMeter && strengthText) {
                updateStrengthMeter(0, password);
            }
            return false;
        }
        
        // Check length
        if (password.length >= 8) {
            strength++;
            if (reqLength && iconLength) {
                updateRequirement(reqLength, iconLength, true);
            }
        }
        
        // Check uppercase
        if (/[A-Z]/.test(password)) {
            strength++;
            if (reqUppercase && iconUppercase) {
                updateRequirement(reqUppercase, iconUppercase, true);
            }
        }
        
        // Check lowercase
        if (/[a-z]/.test(password)) {
            strength++;
            if (reqLowercase && iconLowercase) {
                updateRequirement(reqLowercase, iconLowercase, true);
            }
        }
        
        // Check numbers
        if (/[0-9]/.test(password)) {
            strength++;
            if (reqNumber && iconNumber) {
                updateRequirement(reqNumber, iconNumber, true);
            }
        }
        
        // Check special characters
        if (/[!@#$%^&*(),.?":{}|<>]/.test(password)) {
            strength++;
            if (reqSpecial && iconSpecial) {
                updateRequirement(reqSpecial, iconSpecial, true);
            }
        }
        
        // Update strength meter
        if (strengthMeter && strengthText) {
            return updateStrengthMeter(strength, password);
        }
        
        return strength === 5;
    }

    // Function to check if passwords match (matching inline behavior)
    function validatePasswords() {
        if (passwordInput && confirmPasswordInput && passwordMatch) {
            if (passwordInput.value !== confirmPasswordInput.value && confirmPasswordInput.value !== '') {
                passwordMatch.classList.remove('hidden');
                // Keep normal border color (matching original approach)
                confirmPasswordInput.style.borderColor = 'rgb(209 213 219)';
                return false;
            } else {
                passwordMatch.classList.add('hidden');
                // Keep normal border color
                confirmPasswordInput.style.borderColor = 'rgb(209 213 219)';
                return true;
            }
        }
        return true;
    }

    // Event listener for password input
    if (passwordInput) {
        passwordInput.addEventListener('input', function() {
            checkPasswordStrength(this.value);
            validatePasswords();
        });
    }

    // Event listener for confirm password input
    if (confirmPasswordInput) {
        confirmPasswordInput.addEventListener('input', function() {
            validatePasswords();
        });
    }

    // Make functions available globally for form validation
    window.passwordValidation = {
        checkPasswordStrength: checkPasswordStrength,
        validatePasswords: validatePasswords
    };
}); 