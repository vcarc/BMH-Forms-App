/**
 * Dropdown Component - HTML-First Architecture
 * Enhances existing HTML dropdown structures with interactive behavior
 * Usage: <div data-dropdown="single|multi">...</div>
 */

class Dropdown {
    // Constants
    static TYPES = {
        SINGLE: 'single',
        MULTI: 'multi'
    };

    static CSS_CLASSES = {
        HIDDEN: 'hidden',
        SELECTED: 'text-gray-900',
        PLACEHOLDER: 'text-gray-400',
        ROTATE: 'rotate-180'
    };

    static BREAKPOINT_MD = 768;

    constructor(wrapper) {
        // // console.log('Dropdown: Constructor called for wrapper:', wrapper);
        if (!this.validateWrapper(wrapper)) {
            throw new Error('Invalid wrapper element provided to Dropdown');
        }

        this.wrapper = wrapper;
        this.type = wrapper.getAttribute('data-dropdown');
        // // console.log('Dropdown: Type:', this.type);
        
        if (!this.validateType()) {
            throw new Error('Invalid dropdown type');
        }

        this.config = this.parseConfig();
        this.state = this.initializeState();
        this.elements = {};
        this.eventHandlers = new Map();
        
        // // console.log('Dropdown: About to call init()');
        this.init();
        // // console.log('Dropdown: Constructor completed');
    }

    validateWrapper(wrapper) {
        return wrapper && wrapper.nodeType === Node.ELEMENT_NODE;
    }

    validateType() {
        return Object.values(Dropdown.TYPES).includes(this.type);
    }

    initializeState() {
        return {
            isOpen: false,
            selectedValue: null,
            selectedText: null,
            selectedValues: [],
            selectedItems: new Map()
        };
    }
    
    parseConfig() {
        const maxSelectionsRaw = this.wrapper.getAttribute('data-max-selections');
        const maxSelections = maxSelectionsRaw != null && maxSelectionsRaw !== '' ? parseInt(maxSelectionsRaw, 10) : null;
        return {
            placeholder: this.wrapper.getAttribute('data-placeholder') || 'Selecione uma opção',
            addAll: this.wrapper.getAttribute('data-add-all') === 'true',
            maxSelections: Number.isFinite(maxSelections) && maxSelections > 0 ? maxSelections : null
        };
    }
    
    init() {
        try {
                    // // console.log('Dropdown: init() called');
        this.findElements();
        // // console.log('Dropdown: findElements() completed');
        this.attachEventListeners();
        // // console.log('Dropdown: attachEventListeners() completed');
        this.initializeSelectedValue();
        // // console.log('Dropdown: initializeSelectedValue() completed');
        // // console.log('Dropdown: init() completed successfully');
        } catch (error) {
            console.error('Failed to initialize dropdown:', error);
            throw error;
        }
    }
    
    findElements() {
        // // console.log('Dropdown: findElements() called');
        // Find existing elements in HTML structure
        this.elements.container = this.wrapper.querySelector('.dropdown-container');
        this.elements.dropdown = this.wrapper.querySelector('.dropdown-options');
        this.elements.select = this.wrapper.querySelector('select');
        
        // // console.log('Dropdown: Found elements:', {
        //     container: !!this.elements.container,
        //     dropdown: !!this.elements.dropdown,
        //     select: !!this.elements.select
        // });
        
        if (!this.elements.container || !this.elements.dropdown || !this.elements.select) {
            throw new Error('Required dropdown elements not found in HTML');
        }

        // Cache commonly used elements
        this.elements.textSpan = this.elements.container.querySelector('.text-content');
        this.elements.arrowIcon = this.elements.container.querySelector('svg');
        
        // // console.log('Dropdown: Found additional elements:', {
        //     textSpan: !!this.elements.textSpan,
        //     arrowIcon: !!this.elements.arrowIcon
        // });
        
        // Make wrapper relative for positioning
        this.wrapper.classList.add('relative');
        // // console.log('Dropdown: findElements() completed');
    }

    isMultiSelect() {
        return this.type === Dropdown.TYPES.MULTI;
    }
    
    attachEventListeners() {
        this.setupContainerEvents();
        this.setupDocumentEvents();
        this.setupKeyboardEvents();
        this.setupOptionEvents();
        
        if (this.isMultiSelect()) {
            this.setupResizeEvents();
            this.setupAddAllEvents();
        }
    }

    setupContainerEvents() {
        const handler = this.handleContainerClick.bind(this);
        this.elements.container.addEventListener('click', handler);
        this.eventHandlers.set(this.elements.container, handler);
    }

    setupDocumentEvents() {
        const handler = this.handleDocumentClick.bind(this);
        document.addEventListener('click', handler);
        this.eventHandlers.set(document, handler);
    }

    setupKeyboardEvents() {
        const handler = this.handleKeyDown.bind(this);
        this.elements.container.addEventListener('keydown', handler);
        this.eventHandlers.set(this.elements.container, handler);
    }

    setupOptionEvents() {
        const options = this.elements.dropdown.querySelectorAll('[data-value]');
        options.forEach(option => {
            const handler = this.handleOptionClick.bind(this, option);
            option.addEventListener('click', handler);
            this.eventHandlers.set(option, handler);
        });
    }

    setupAddAllEvents() {
        const addAllBtn = this.elements.dropdown.querySelector('.add-all-btn');
        // // console.log('Dropdown: setupAddAllEvents - found add-all-btn:', !!addAllBtn);
        if (addAllBtn) {
            const handler = this.handleAddAllClick.bind(this);
            addAllBtn.addEventListener('click', handler);
            this.eventHandlers.set(addAllBtn, handler);
            // // console.log('Dropdown: setupAddAllEvents - event listener attached');
        } else {
            // // console.log('Dropdown: setupAddAllEvents - add-all-btn not found');
        }
    }

    setupResizeEvents() {
        const handler = this.handleResize.bind(this);
        window.addEventListener('resize', handler);
        this.eventHandlers.set(window, handler);
    }

    handleContainerClick(event) {
        event.stopPropagation();
        this.toggle();
    }

    handleDocumentClick(event) {
        if (!this.wrapper.contains(event.target)) {
            this.close();
        }
    }

    handleKeyDown(event) {
        switch (event.key) {
            case 'Enter':
            case ' ':
                event.preventDefault();
                this.toggle();
                break;
            case 'Escape':
                this.close();
                break;
        }
    }

    handleOptionClick(optionElement, event) {
        // // console.log('Dropdown: handleOptionClick called');
        event.stopPropagation();
        
        const value = optionElement.getAttribute('data-value');
        const text = optionElement.textContent;
        // // console.log('Dropdown: Option clicked - value:', value, 'text:', text);
        
        if (this.isMultiSelect()) {
            // // console.log('Dropdown: Handling as multi-select');
            this.handleMultiSelectClick(value, text);
        } else {
            // // console.log('Dropdown: Handling as single-select');
            this.handleSingleSelectClick(value, text);
        }
    }

    handleMultiSelectClick(value, text) {
        // // console.log('Dropdown: handleMultiSelectClick called with:', value, text);
        if (!this.state.selectedItems.has(value)) {
            // // console.log('Dropdown: Value not already selected, adding');
            this.addMultiSelectOption(value, text);
            this.updateOptionStyles();
        } else {
            // // console.log('Dropdown: Value already selected, skipping');
        }
    }

    handleSingleSelectClick(value, text) {
        this.selectOption(value, text);
        this.close();
    }

    handleAddAllClick(event) {
        // // console.log('Dropdown: handleAddAllClick called');
        event.stopPropagation();
        this.selectAllOptions();
    }

    handleResize() {
        this.setMultiSelectHeight();
    }
    
    toggle() {
        this.state.isOpen ? this.close() : this.open();
    }
    
    open() {
        this.elements.dropdown.classList.remove(Dropdown.CSS_CLASSES.HIDDEN);
        this.rotateArrowIcon(true);
        this.state.isOpen = true;
        
        Dropdown.closeAll(this);
    }
    
    close() {
        this.elements.dropdown.classList.add(Dropdown.CSS_CLASSES.HIDDEN);
        this.rotateArrowIcon(false);
        this.state.isOpen = false;
    }

    rotateArrowIcon(rotate) {
        if (!this.elements.arrowIcon) return;
        
        if (rotate) {
            this.elements.arrowIcon.classList.add(Dropdown.CSS_CLASSES.ROTATE);
        } else {
            this.elements.arrowIcon.classList.remove(Dropdown.CSS_CLASSES.ROTATE);
        }
    }
    
    selectOption(value, text) {
        this.state.selectedValue = value;
        this.state.selectedText = text;
        
        this.updateSelectElement(value);
        this.updateDisplay(text);
        this.dispatchChangeEvent();
    }

    updateSelectElement(value) {
        this.elements.select.value = value;
    }

    updateDisplay(text) {
        this.elements.textSpan.textContent = text;
        this.elements.textSpan.classList.remove(Dropdown.CSS_CLASSES.PLACEHOLDER);
        this.elements.textSpan.classList.add(Dropdown.CSS_CLASSES.SELECTED);
    }

    dispatchChangeEvent() {
        const changeEvent = new Event('change', { bubbles: true });
        this.elements.select.dispatchEvent(changeEvent);
    }
    
    initializeSelectedValue() {
        if (this.isMultiSelect()) return;
        
        const selectedOption = this.elements.select.options[this.elements.select.selectedIndex];
        if (selectedOption && selectedOption.value && !this.isDefaultValue(selectedOption.value)) {
            this.selectOption(selectedOption.value, selectedOption.textContent);
        }
    }

    isDefaultValue(value) {
        // Treat these as default/placeholder values, not selected values
        const defaultValues = ['', 'all'];
        return defaultValues.includes(value);
    }

    updateOptionStyles() {
        if (!this.isMultiSelect()) return;
        
        const options = this.elements.dropdown.querySelectorAll('[data-value]');
        options.forEach(option => {
            const value = option.getAttribute('data-value');
            const isSelected = this.state.selectedItems.has(value);
            
            if (isSelected) {
                option.classList.add('bg-gray-100');
                option.classList.remove('hover:bg-gray-100');
            } else {
                option.classList.remove('bg-gray-100');
                option.classList.add('hover:bg-gray-100');
            }
        });
    }
    
    // Multi-select methods
    addMultiSelectOption(value, text) {
        // // console.log('Dropdown: addMultiSelectOption called with:', value, text);
        if (this.state.selectedItems.has(value)) {
            // // console.log('Dropdown: Value already selected, skipping');
            return;
        }
        if (this.config.maxSelections != null && this.state.selectedItems.size >= this.config.maxSelections) {
            return;
        }

        const badge = this.createBadge(value, text);
        this.addBadgeToContainer(badge);
        this.updateMultiSelectState(value, text, badge);
        this.handleFirstSelection();
        this.updateMultiSelectElement();
        this.setMultiSelectHeight();
        this.updateOptionStyles();
        this.dispatchChangeEvent();
        // // console.log('Dropdown: addMultiSelectOption completed for:', value);
    }

    createBadge(value, text) {
        const badge = document.createElement('div');
        badge.className = 'bg-gray-100 px-2 rounded-md flex items-center text-sm h-[25px] my-1 md:my-0';
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'ml-1 text-gray-500 hover:text-gray-700 md:p-0 p-1';
        remove.dataset.value = value;
        remove.textContent = '×';
        badge.append(text, ' ', remove);

        const removeHandler = this.handleBadgeRemove.bind(this, value);
        badge.querySelector('button').addEventListener('click', removeHandler);
        this.eventHandlers.set(badge.querySelector('button'), removeHandler);

        return badge;
    }

    addBadgeToContainer(badge) {
        if (this.isMultiSelect()) {
            // For multi-select, add to the inner flex container (before the arrow)
            const innerContainer = this.elements.container.querySelector('.flex');
            if (innerContainer) {
                innerContainer.appendChild(badge);
            } else {
                this.elements.container.appendChild(badge);
            }
        } else {
            this.elements.container.appendChild(badge);
        }
    }

    updateMultiSelectState(value, text, badge) {
        this.state.selectedItems.set(value, { text, badge });
        this.state.selectedValues.push(value);
    }

    handleFirstSelection() {
        if (this.state.selectedItems.size === 1) {
            this.elements.textSpan.style.display = 'none';
        }
    }

    handleBadgeRemove(value, event) {
        event.stopPropagation();
        this.removeMultiSelectOption(value);
    }

    removeMultiSelectOption(value) {
        const item = this.state.selectedItems.get(value);
        if (!item) return;

        this.removeBadge(item.badge);
        this.updateStateAfterRemoval(value);
        this.handleLastRemoval();
        this.updateMultiSelectElement();
        this.updateOptionStyles();
        this.dispatchChangeEvent();
    }

    removeBadge(badge) {
        const button = badge.querySelector('button');
        if (button && this.eventHandlers.has(button)) {
            this.eventHandlers.delete(button);
        }
        badge.remove();
    }

    updateStateAfterRemoval(value) {
        this.state.selectedItems.delete(value);
        this.state.selectedValues = this.state.selectedValues.filter(v => v !== value);
    }

    handleLastRemoval() {
        if (this.state.selectedItems.size === 0) {
            this.showPlaceholder();
            this.resetHeight();
        }
    }

    showPlaceholder() {
        this.elements.textSpan.style.display = 'block';
        this.elements.textSpan.textContent = this.config.placeholder;
    }

    resetHeight() {
        const isMobile = window.innerWidth < Dropdown.BREAKPOINT_MD;
        this.elements.container.style.height = isMobile ? 'auto' : '38px';
    }

    selectAllOptions() {
        // // console.log('Dropdown: selectAllOptions called');
        this.clearAllSelections();

        const options = this.elements.dropdown.querySelectorAll('[data-value]');
        // // console.log('Dropdown: Found options:', options.length);
        options.forEach(option => {
            const value = option.getAttribute('data-value');
            const text = option.textContent;
            // // console.log('Dropdown: Processing option:', value, text);
            if (value) {
                this.addMultiSelectOption(value, text);
            }
        });

        // // console.log('Dropdown: selectAllOptions completed. Selected values:', this.state.selectedValues);
        this.close();
    }

    clearAllSelections() {
        // Clean up event handlers before removing badges
        this.state.selectedItems.forEach(item => {
            this.removeBadge(item.badge);
        });

        this.resetMultiSelectState();
        this.showPlaceholder();
        this.resetHeight();
        this.updateMultiSelectElement();
        this.dispatchChangeEvent();
    }

    resetMultiSelectState() {
        this.state.selectedItems.clear();
        this.state.selectedValues = [];
    }

    updateMultiSelectElement() {
        // Clear ALL existing options
        this.elements.select.innerHTML = '';
        
        // Debug: Log what we're about to add
        // // console.log('Dropdown: updateMultiSelectElement called');
        // // console.log('Dropdown: selectedValues:', this.state.selectedValues);
        
        // For multi-select, we need to use a different approach
        // Instead of trying to set multiple options as selected, we'll create hidden input fields
        if (this.isMultiSelect()) {
            // Find the form that contains this dropdown
            const form = this.wrapper.closest('form');
            if (!form) {
                console.error('Dropdown: Could not find parent form');
                return;
            }
            
            // Remove any existing hidden inputs from this form
            const existingInputs = form.querySelectorAll('input[name="forms"]');
            existingInputs.forEach(input => input.remove());
            
            // Create hidden input fields for each selected value
            this.state.selectedValues.forEach(value => {
                const input = document.createElement('input');
                input.type = 'hidden';
                input.name = 'forms';
                input.value = value;
                form.appendChild(input);
            });
            
            // For multi-select, we don't add any options to the select element
            // to avoid conflicts with the hidden inputs
            // The select element should remain empty for multi-select
            // Also remove the required attribute to prevent validation errors
            this.elements.select.removeAttribute('required');
        } else {
            // Single select - use the original approach
            // Ensure the select element has the required attribute for single select
            this.elements.select.setAttribute('required', 'required');
            
            this.state.selectedValues.forEach(value => {
                const option = document.createElement('option');
                option.value = value;
                option.selected = true;
                option.setAttribute('selected', 'selected');
                this.elements.select.appendChild(option);
                // // console.log('Dropdown: Added option:', value, 'selected:', option.selected, 'hasSelectedAttr:', option.hasAttribute('selected'));
            });
        }
        
        // Also set the data attribute for backward compatibility
        this.elements.select.setAttribute('data-selected-values', JSON.stringify(this.state.selectedValues));
        
        // Debug: Log final state
        // // console.log('Dropdown: Final select options:', Array.from(this.elements.select.options).map(opt => ({ value: opt.value, selected: opt.selected, hasSelectedAttr: opt.hasAttribute('selected') })));
        
        // Dispatch custom event for external listeners
        const event = new CustomEvent('dropdownUpdated', {
            detail: {
                selectedValues: this.state.selectedValues,
                selectElement: this.elements.select
            }
        });
        this.elements.select.dispatchEvent(event);
    }

    setMultiSelectHeight() {
        const isMobile = window.innerWidth < Dropdown.BREAKPOINT_MD;
        
        if (isMobile) {
            this.elements.container.style.height = 'auto';
        } else {
            this.elements.container.style.height = '38px';
            this.elements.container.style.overflow = 'hidden';
            this.elements.container.style.whiteSpace = 'nowrap';
        }
    }
    
    // Public API methods
    setValue(value) {
        const option = Array.from(this.elements.select.options).find(opt => opt.value === value);
        if (option) {
            this.selectOption(option.value, option.textContent);
        }
    }
    
    getValue() {
        return this.isMultiSelect() ? this.state.selectedValues : this.state.selectedValue;
    }
    
    clear() {
        if (this.isMultiSelect()) {
            this.clearAllSelections();
        } else {
            this.clearSingleSelection();
        }
    }

    clearSingleSelection() {
        this.state.selectedValue = null;
        this.state.selectedText = null;
        this.elements.select.value = '';
        this.elements.textSpan.textContent = this.config.placeholder;
        this.elements.textSpan.classList.add(Dropdown.CSS_CLASSES.PLACEHOLDER);
        this.elements.textSpan.classList.remove(Dropdown.CSS_CLASSES.SELECTED);
        this.dispatchChangeEvent();
    }

    destroy() {
        // Clean up event handlers
        this.eventHandlers.forEach((handler, element) => {
            if (element === document) {
                element.removeEventListener('click', handler);
            } else if (element === window) {
                element.removeEventListener('resize', handler);
            } else {
                element.removeEventListener('click', handler);
                element.removeEventListener('keydown', handler);
            }
        });
        
        this.eventHandlers.clear();
        
        // Show original select
        this.elements.select.style.display = '';
        
        // Remove instance reference
        delete this.wrapper.dropdownInstance;
    }
    
    // Static methods
    static closeAll(except = null) {
        document.querySelectorAll('[data-dropdown]').forEach(wrapper => {
            if (wrapper.dropdownInstance && wrapper.dropdownInstance !== except) {
                wrapper.dropdownInstance.close();
            }
        });
    }
    
    static initializeAll() {
        const dropdownElements = document.querySelectorAll('[data-dropdown]');
        // // console.log('Dropdown: initializeAll called, found', dropdownElements.length, 'dropdowns');
        const instances = [];
        
        dropdownElements.forEach((wrapper, index) => {
            if (!wrapper.dropdownInstance) {
                try {
                    // // console.log('Dropdown: Initializing dropdown', index, 'with type:', wrapper.getAttribute('data-dropdown'));
                    wrapper.dropdownInstance = new Dropdown(wrapper);
                    instances.push(wrapper.dropdownInstance);
                    // // console.log('Dropdown: Successfully initialized dropdown', index);
                } catch (error) {
                    console.error('Failed to initialize dropdown:', error);
                }
            } else {
                // // console.log('Dropdown: Dropdown', index, 'already initialized');
            }
        });
        
        // // console.log('Dropdown: initializeAll completed, created', instances.length, 'instances');
        return instances;
    }
    
    static getInstance(element) {
        const wrapper = typeof element === 'string' ? 
            document.getElementById(element) : 
            element;
        
        return wrapper?.dropdownInstance || null;
    }
}

// Auto-initialize on DOM content loaded
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        Dropdown.initializeAll();
    });
} else {
    Dropdown.initializeAll();
}

// Export for global access
window.Dropdown = Dropdown;

// Export for module systems
if (typeof module !== 'undefined' && module.exports) {
    module.exports = Dropdown;
} 