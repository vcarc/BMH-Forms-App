/**
 * Search Component
 * Universal search functionality for dropdowns, table filtering, and autocomplete
 * Configurable via data attributes for maximum reusability
 */

// ===========================================
// DEBUG CONFIGURATION
// ===========================================
const SEARCH_DEBUG_MODE = false; // Set to false to disable all debug logging

// Debug utility function for Search
const searchDebug = {
    log: (...args) => {
        if (SEARCH_DEBUG_MODE) {
            // console.log('[SEARCH DEBUG]', ...args);
        }
    },
    error: (...args) => {
        if (SEARCH_DEBUG_MODE) {
            console.error('[SEARCH DEBUG ERROR]', ...args);
        }
    },
    warn: (...args) => {
        if (SEARCH_DEBUG_MODE) {
            console.warn('[SEARCH DEBUG WARN]', ...args);
        }
    },
    info: (...args) => {
        if (SEARCH_DEBUG_MODE) {
            console.info('[SEARCH DEBUG INFO]', ...args);
        }
    }
};

class Search {
    constructor(element) {
        this.input = element;
        this.config = this.parseConfig();
        this.debounceTimer = null;
        this.selectedItem = null;
        this.isInitialized = false;
        
        this.init();
    }
    
    /**
     * Parse configuration from data attributes
     */
    parseConfig() {
        const dataset = this.input.dataset;
        
        return {
            // Search behavior
            mode: dataset.searchMode || 'filter', // 'dropdown', 'filter', 'autocomplete'
            minChars: parseInt(dataset.searchMinChars) || 0,
            debounceTime: parseInt(dataset.searchDebounce) || 300,
            caseSensitive: dataset.searchCaseSensitive === 'true',
            
            // Target elements
            dropdown: dataset.searchDropdown, // ID of dropdown container
            targetTable: dataset.searchTarget, // ID of table/container to filter
            selectElement: dataset.searchSelect, // ID of hidden select element
            
            // Search fields (for dropdown mode)
            searchFields: dataset.searchFields ? 
                dataset.searchFields.split(',').map(f => f.trim()) : 
                ['textContent', 'data-name', 'value'],
            
            // UI text
            placeholder: dataset.searchPlaceholder || 'Digite para pesquisar...',
            noResultsText: dataset.searchNoResults || 'Nenhum resultado encontrado',
            minCharsText: dataset.searchMinCharsText || `Digite pelo menos {min} caracteres...`,
            
            // Accordion expansion (for special filtering with accordions)
            accordionExpand: dataset.searchAccordionExpand === 'true',
            
            // Callbacks
            onSelect: dataset.searchOnSelect, // Function name to call on selection
            onChange: dataset.searchOnChange  // Function name to call on change
        };
    }
    
    /**
     * Initialize the search component
     */
    init() {
        if (this.isInitialized) return;
        
        // Set placeholder if provided
        if (this.config.placeholder) {
            this.input.placeholder = this.config.placeholder;
        }
        
        // Initialize based on mode
        switch (this.config.mode) {
            case 'dropdown':
                this.initDropdownMode();
                break;
            case 'filter':
                this.initFilterMode();
                break;
            case 'autocomplete':
                this.initAutocompleteMode();
                break;
                    default:
            searchDebug.warn('Unknown mode', this.config.mode);
        }
        
        this.isInitialized = true;
    }
    
    /**
     * Initialize dropdown search mode (replaces patientSearch.js)
     */
    initDropdownMode() {
        if (!this.config.dropdown || !this.config.selectElement) {
            searchDebug.error('dropdown mode requires data-search-dropdown and data-search-select');
            return;
        }
        
        this.dropdown = document.getElementById(this.config.dropdown);
        this.selectElement = document.getElementById(this.config.selectElement);
        
        if (!this.dropdown || !this.selectElement) {
            searchDebug.error('dropdown or select element not found');
            return;
        }
        
        // Set up event listeners
        this.input.addEventListener('focus', () => this.handleDropdownFocus());
        this.input.addEventListener('input', () => this.handleDropdownInput());
        
        // Handle outside clicks
        document.addEventListener('click', (e) => this.handleOutsideClick(e));
        
        // Initialize dropdown
        this.populateDropdown('');
        this.dropdown.classList.add('hidden');
        
        // If there's a pre-selected value, show it
        this.initializeSelectedValue();
    }
    
    /**
     * Initialize filter mode (replaces table filtering)
     */
    initFilterMode() {
        if (!this.config.targetTable) {
            searchDebug.error('filter mode requires data-search-target');
            return;
        }
        
        this.targetContainer = document.getElementById(this.config.targetTable);
        if (!this.targetContainer) {
            searchDebug.error('target container not found');
            return;
        }
        
        // Set up event listener
        this.input.addEventListener('input', () => this.handleFilterInput());
        this.input.addEventListener('keyup', () => this.handleFilterInput()); // For compatibility
    }
    
    /**
     * Initialize autocomplete mode (for future expansion)
     */
    initAutocompleteMode() {
        // Future implementation for autocomplete functionality
        searchDebug.log('Autocomplete mode - to be implemented');
    }
    
    /**
     * Handle dropdown focus event
     */
    handleDropdownFocus() {
        // Don't show dropdown on initial focus (matches current behavior)
        this.dropdown.classList.add('hidden');
    }
    
    /**
     * Handle dropdown input with debouncing
     */
    handleDropdownInput() {
        this.selectedItem = null;
        const filter = this.input.value.toLowerCase();
        
        clearTimeout(this.debounceTimer);
        
        if (filter.length > 0) {
            this.debounceTimer = setTimeout(() => {
                this.populateDropdown(filter);
                this.dropdown.classList.remove('hidden');
            }, this.config.debounceTime);
        } else {
            this.dropdown.classList.add('hidden');
        }
    }
    
    /**
     * Handle filter input
     */
    handleFilterInput() {
        const searchTerm = this.config.caseSensitive ? 
            this.input.value : 
            this.input.value.toLowerCase();
        
        if (this.config.debounceTime > 0) {
            clearTimeout(this.debounceTimer);
            this.debounceTimer = setTimeout(() => {
                this.filterElements(searchTerm);
            }, this.config.debounceTime);
        } else {
            this.filterElements(searchTerm);
        }
    }
    
    /**
     * Populate dropdown with filtered options
     */
    populateDropdown(filter) {
        this.dropdown.innerHTML = '';
        let matchFound = false;
        
        // If filter is empty or less than minChars, show prompt
        if (filter === '' || filter.length < this.config.minChars) {
            const div = document.createElement('div');
            div.className = 'p-2 text-sm text-gray-500 text-center';
            if (filter === '') {
                div.textContent = this.config.placeholder;
            } else {
                div.textContent = this.config.minCharsText.replace('{min}', this.config.minChars);
            }
            this.dropdown.appendChild(div);
            return;
        }
        
        // Search through select options
        Array.from(this.selectElement.options).forEach(option => {
            if (option.value === '') return; // Skip placeholder option
            
            if (this.matchesSearch(option, filter)) {
                matchFound = true;
                const div = this.createDropdownItem(option);
                this.dropdown.appendChild(div);
            }
        });
        
        // Show "No results found" if no matches
        if (!matchFound) {
            const div = document.createElement('div');
            div.className = 'p-2 text-sm text-gray-500 text-center';
            div.textContent = this.config.noResultsText;
            this.dropdown.appendChild(div);
        }
    }
    
    /**
     * Check if option matches search criteria
     */
    matchesSearch(option, filter) {
        return this.config.searchFields.some(field => {
            let value = '';
            switch (field) {
                case 'textContent':
                case 'text':
                    value = option.text.toLowerCase();
                    break;
                case 'value':
                    value = option.value.toLowerCase();
                    break;
                default:
                    value = (option.getAttribute(field) || '').toLowerCase();
            }
            return value.includes(filter);
        });
    }
    
    /**
     * Create dropdown item element
     */
    createDropdownItem(option) {
        const div = document.createElement('div');
        div.className = 'p-2 text-sm hover:bg-gray-100 cursor-pointer h-[38px] flex items-center';
        div.textContent = option.text;
        div.setAttribute('data-value', option.value);
        
        div.addEventListener('click', (e) => {
            e.stopPropagation();
            this.selectOption(option.value, option.text);
            this.dropdown.classList.add('hidden');
        });
        
        return div;
    }
    
    /**
     * Select an option in dropdown mode
     */
    selectOption(value, text) {
        this.selectElement.value = value;
        this.input.value = text;
        this.selectedItem = { value, text };
        
        // Dispatch change event
        const changeEvent = new Event('change', { bubbles: true });
        this.selectElement.dispatchEvent(changeEvent);
        
        // Call custom callback if provided
        if (this.config.onSelect && typeof window[this.config.onSelect] === 'function') {
            window[this.config.onSelect](value, text);
        }
    }
    
    /**
     * Filter elements in filter mode
     */
    filterElements(searchTerm) {
        const elements = this.targetContainer.querySelectorAll('tbody tr, .filterable-item, [data-filterable]');
        
        elements.forEach(element => {
            const textContent = element.textContent.toLowerCase();
            const matches = this.config.caseSensitive ? 
                element.textContent.includes(searchTerm) :
                textContent.includes(searchTerm);
            
            if (matches || searchTerm === '') {
                element.style.display = '';
            } else {
                element.style.display = 'none';
            }
        });
        
        // Handle accordion expansion if enabled
        if (this.config.accordionExpand && searchTerm) {
            this.handleAccordionExpansion(searchTerm);
        } else if (this.config.accordionExpand && !searchTerm) {
            this.collapseAllAccordions();
        }
        
        // Call custom callback if provided
        if (this.config.onChange && typeof window[this.config.onChange] === 'function') {
            window[this.config.onChange](searchTerm);
        }
    }
    
    /**
     * Handle accordion expansion for matching patients
     */
    handleAccordionExpansion(searchTerm) {
        const searchLower = searchTerm.toLowerCase();
        
        // Get all professional sections with accordion triggers
        const accordionTriggers = document.querySelectorAll('[data-accordion-trigger]');
        
        accordionTriggers.forEach(trigger => {
            const targetId = trigger.getAttribute('data-accordion-trigger');
            const sectionContent = document.getElementById(targetId);
            
            if (!sectionContent) return;
            
            const patientRows = sectionContent.querySelectorAll('.patient-row');
            let sectionHasVisiblePatients = false;
            
            // Check if any patients in this section match the search
            patientRows.forEach(row => {
                const patientName = (row.dataset.patientName || '').toLowerCase();
                const professionalName = (row.dataset.professionalName || '').toLowerCase();
                const isVisible = row.style.display !== 'none';
                
                if (isVisible && (patientName.includes(searchLower) || professionalName.includes(searchLower))) {
                    sectionHasVisiblePatients = true;
                }
            });
            
            // Auto-expand sections that have matching patients
            if (sectionHasVisiblePatients) {
                this.expandAccordion(targetId);
            }
        });
    }
    
    /**
     * Expand a specific accordion section
     */
    expandAccordion(targetId) {
        const content = document.getElementById(targetId);
        const icon = document.querySelector(`[data-accordion-icon="${targetId}"]`);
        
        if (content && icon) {
            content.style.maxHeight = content.scrollHeight + 'px';
            content.style.opacity = '1';
            content.style.visibility = 'visible';
            content.classList.add('expanded');
            
            icon.style.transform = 'rotate(180deg)';
        }
    }
    
    /**
     * Collapse all accordion sections
     */
    collapseAllAccordions() {
        const accordionTriggers = document.querySelectorAll('[data-accordion-trigger]');
        
        accordionTriggers.forEach(trigger => {
            const targetId = trigger.getAttribute('data-accordion-trigger');
            const content = document.getElementById(targetId);
            const icon = document.querySelector(`[data-accordion-icon="${targetId}"]`);
            
            if (content && icon) {
                content.style.maxHeight = '0px';
                content.style.opacity = '0';
                content.style.visibility = 'hidden';
                content.classList.remove('expanded');
                
                icon.style.transform = 'rotate(0deg)';
            }
        });
    }
    
    /**
     * Handle clicks outside dropdown
     */
    handleOutsideClick(e) {
        if (this.config.mode !== 'dropdown') return;
        
        if (e.target !== this.input && !this.dropdown.contains(e.target)) {
            this.dropdown.classList.add('hidden');
            
            // Reset to selected value or clear if nothing selected
            if (this.selectedItem) {
                this.input.value = this.selectedItem.text;
            } else if (this.selectElement.value) {
                const selectedOption = this.selectElement.options[this.selectElement.selectedIndex];
                this.input.value = selectedOption.text;
                this.selectedItem = { value: selectedOption.value, text: selectedOption.text };
            } else {
                this.input.value = '';
            }
        }
    }
    
    /**
     * Initialize with pre-selected value
     */
    initializeSelectedValue() {
        if (this.selectElement.value) {
            const selectedOption = this.selectElement.options[this.selectElement.selectedIndex];
            this.input.value = selectedOption.text;
            this.selectedItem = { value: selectedOption.value, text: selectedOption.text };
        }
    }
    
    /**
     * Public method to programmatically set value
     */
    setValue(value, text) {
        if (this.config.mode === 'dropdown') {
            this.selectOption(value, text);
        } else {
            this.input.value = text || value;
        }
    }
    
    /**
     * Public method to clear search
     */
    clear() {
        this.input.value = '';
        this.selectedItem = null;
        
        if (this.config.mode === 'dropdown') {
            this.selectElement.value = '';
            this.dropdown.classList.add('hidden');
        } else if (this.config.mode === 'filter') {
            this.filterElements('');
        }
    }
    
    /**
     * Public method to get current value
     */
    getValue() {
        if (this.config.mode === 'dropdown') {
            return this.selectedItem;
        }
        return this.input.value;
    }
    
    /**
     * Static method to initialize all search inputs
     */
    static initializeAll() {
        const searchInputs = document.querySelectorAll('.search-component, [data-search-mode]');
        const instances = [];
        
        searchInputs.forEach(input => {
            if (!input.searchInstance) {
                input.searchInstance = new Search(input);
                instances.push(input.searchInstance);
            }
        });
        
        return instances;
    }
    
    /**
     * Static method to get instance from element
     */
    static getInstance(element) {
        const input = typeof element === 'string' ? 
            document.getElementById(element) : 
            element;
        
        return input ? input.searchInstance : null;
    }
}

// Auto-initialize on DOM content loaded
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        Search.initializeAll();
    });
} else {
    Search.initializeAll();
}

// Export for global access
window.Search = Search;

// Export for module systems
if (typeof module !== 'undefined' && module.exports) {
    module.exports = Search;
} 