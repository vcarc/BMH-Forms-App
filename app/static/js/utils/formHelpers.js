/**
 * Form helper utilities for handling complex form interactions
 */

/**
 * Create hidden inputs for multi-select dropdown values
 * @param {HTMLFormElement} form - The form element
 * @param {string} selectId - The ID of the multi-select dropdown
 * @param {string} inputName - The name attribute for the hidden inputs
 * @param {string} containerId - Optional container ID for the hidden inputs
 */
function createMultiSelectHiddenInputs(form, selectId, inputName, containerId = null) {
    const selectElement = document.getElementById(selectId);
    if (!selectElement || !selectElement.dropdownInstance) {
        console.warn(`Multi-select dropdown with ID "${selectId}" not found or not initialized`);
        return;
    }

    const dropdown = selectElement.dropdownInstance;
    if (!dropdown.config.multiSelect) {
        console.warn(`Dropdown with ID "${selectId}" is not configured for multi-select`);
        return;
    }

    // Get or create container for hidden inputs
    let container;
    if (containerId) {
        container = document.getElementById(containerId);
        if (!container) {
            container = document.createElement('div');
            container.id = containerId;
            container.style.display = 'none';
            form.appendChild(container);
        }
    } else {
        container = form;
    }

    // Remove existing hidden inputs with the same name
    const existingInputs = container.querySelectorAll(`input[name="${inputName}"]`);
    existingInputs.forEach(input => input.remove());

    // Create new hidden inputs for selected values
    const selectedValues = dropdown.getSelectedValues();
    selectedValues.forEach(value => {
        const input = document.createElement('input');
        input.type = 'hidden';
        input.name = inputName;
        input.value = value;
        container.appendChild(input);
    });
}

/**
 * Setup form submission handler for multi-select dropdowns
 * @param {string} formId - The ID of the form
 * @param {Array} multiSelectConfigs - Array of {selectId, inputName, containerId} objects
 */
function setupMultiSelectFormSubmission(formId, multiSelectConfigs) {
    const form = document.getElementById(formId);
    if (!form) {
        console.warn(`Form with ID "${formId}" not found`);
        return;
    }

    form.addEventListener('submit', function(e) {
        // Create hidden inputs for each multi-select dropdown
        multiSelectConfigs.forEach(config => {
            createMultiSelectHiddenInputs(
                form, 
                config.selectId, 
                config.inputName, 
                config.containerId
            );
        });
    });
}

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

// Form Helpers Utility Module
class FormHelpers {
    /**
     * Handle AJAX responses consistently across the app
     * @param {Response} response - Fetch response object
     * @param {Object} options - Additional options
     * @returns {Promise<Object>} Parsed response data
     */
    static async handleAjaxResponse(response, options = {}) {
        const { 
            showFlashMessages = true, 
            defaultErrorMessage = 'Erro na requisição. Tente novamente.',
            defaultSuccessMessage = null
        } = options;

        try {
            const data = await response.json();
            
            // Handle flash messages if enabled
            if (showFlashMessages && window.flashMessagesInstance) {
                if (response.ok && data.success) {
                    if (data.message) {
                        window.flashMessagesInstance.addFlashMessage(data.message, data.category || 'success');
                    } else if (defaultSuccessMessage) {
                        window.flashMessagesInstance.addFlashMessage(defaultSuccessMessage, 'success');
                    }
                } else {
                    const errorMessage = data.error || defaultErrorMessage;
                    window.flashMessagesInstance.addFlashMessage(errorMessage, data.category || 'error');
                }
            }
            
            return data;
        } catch (error) {
            console.error('Error parsing AJAX response:', error);
            
            // Handle flash messages for parsing errors
            if (showFlashMessages && window.flashMessagesInstance) {
                window.flashMessagesInstance.addFlashMessage(defaultErrorMessage, 'error');
            }
            
            return {
                success: false,
                error: defaultErrorMessage,
                category: 'error'
            };
        }
    }

    /**
     * Make AJAX requests with consistent error handling
     * @param {string} url - Request URL
     * @param {Object} options - Fetch options
     * @param {Object} flashOptions - Flash message options
     * @returns {Promise<Object>} Response data
     */
    static async makeAjaxRequest(url, options = {}, flashOptions = {}) {
        try {
            const response = await fetch(url, {
                headers: {
                    'Content-Type': 'application/json',
                    ...options.headers
                },
                ...options
            });
            
            return await this.handleAjaxResponse(response, flashOptions);
        } catch (error) {
            console.error('AJAX request failed:', error);
            
            const errorData = {
                success: false,
                error: flashOptions.defaultErrorMessage || 'Erro na requisição. Tente novamente.',
                category: 'error'
            };
            
            // Handle flash messages for network errors
            if (flashOptions.showFlashMessages !== false && window.flashMessagesInstance) {
                window.flashMessagesInstance.addFlashMessage(errorData.error, 'error');
            }
            
            return errorData;
        }
    }

    /**
     * Validate form data before submission
     * @param {Object} data - Form data to validate
     * @param {Object} rules - Validation rules
     * @returns {Object} Validation result
     */
    static validateFormData(data, rules) {
        const errors = [];
        
        for (const [field, rule] of Object.entries(rules)) {
            const value = data[field];
            
            if (rule.required && (!value || value.trim() === '')) {
                errors.push(rule.message || `${field} é obrigatório`);
            }
            
            if (rule.pattern && value && !rule.pattern.test(value)) {
                errors.push(rule.message || `${field} tem formato inválido`);
            }
            
            if (rule.minLength && value && value.length < rule.minLength) {
                errors.push(rule.message || `${field} deve ter pelo menos ${rule.minLength} caracteres`);
            }
        }
        
        return {
            isValid: errors.length === 0,
            errors: errors
        };
    }

    /**
     * Debounce function to prevent excessive API calls
     * @param {Function} func - Function to debounce
     * @param {number} wait - Wait time in milliseconds
     * @returns {Function} Debounced function
     */
    static debounce(func, wait) {
        let timeout;
        return function executedFunction(...args) {
            const later = () => {
                clearTimeout(timeout);
                func(...args);
            };
            clearTimeout(timeout);
            timeout = setTimeout(later, wait);
        };
    }

    /**
     * Throttle function to limit API call frequency
     * @param {Function} func - Function to throttle
     * @param {number} limit - Time limit in milliseconds
     * @returns {Function} Throttled function
     */
    static throttle(func, limit) {
        let inThrottle;
        return function() {
            const args = arguments;
            const context = this;
            if (!inThrottle) {
                func.apply(context, args);
                inThrottle = true;
                setTimeout(() => inThrottle = false, limit);
            }
        };
    }
}

// Export for global access (for backward compatibility)
window.FormHelpers = FormHelpers;

// ES6 module export
export { 
    FormHelpers,
    createMultiSelectHiddenInputs,
    setupMultiSelectFormSubmission,
    formatCPF,
    setupCPFFormatting
}; 