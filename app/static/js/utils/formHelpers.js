/**
 * Form helper utilities for handling complex form interactions
 */

/**
 * Format CPF input with automatic dots and dash
 * @param {string} value - The raw CPF value
 * @returns {string} - Formatted CPF value
 */
function formatCPF(value) {
    // Remove all non-digits
    let cleanValue = value.replace(/\D/g, '');
    
    // Limit to 11 digits
    if (cleanValue.length > 11) {
        cleanValue = cleanValue.substring(0, 11);
    }
    
    // Apply CPF mask
    if (cleanValue.length > 9) {
        return cleanValue.replace(/^(\d{3})(\d{3})(\d{3})(\d{2})$/, '$1.$2.$3-$4');
    } else if (cleanValue.length > 6) {
        return cleanValue.replace(/^(\d{3})(\d{3})(\d{3})$/, '$1.$2.$3');
    } else if (cleanValue.length > 3) {
        return cleanValue.replace(/^(\d{3})(\d{3})$/, '$1.$2');
    }
    
    return cleanValue;
}

/**
 * Setup CPF input formatting for an input element
 * @param {HTMLInputElement} inputElement - The CPF input element
 */
function setupCPFFormatting(inputElement) {
    if (!inputElement) {
        console.warn('CPF input element not found');
        return;
    }
    
    // Add input event listener for formatting
    inputElement.addEventListener('input', function(e) {
        const formattedValue = formatCPF(e.target.value);
        e.target.value = formattedValue;
    });
    
    // Add placeholder if not already set
    if (!inputElement.placeholder) {
        inputElement.placeholder = '000.000.000-00';
    }
    
    // Set input mode to numeric for mobile keyboards
    inputElement.setAttribute('inputmode', 'numeric');
}

export { setupCPFFormatting };
