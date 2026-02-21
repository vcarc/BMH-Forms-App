/**
 * TabToggle Component - Universal Tab and Accordion Manager
 * HTML-First, Data-Attribute Driven Component for Tab and Accordion Functionality
 * Provides comprehensive tab switching and accordion collapse/expand functionality
 * 
 * Usage:
 * Tabs: <button data-toggle-type="tabs" data-tab-target="content-id">Tab</button>
 * Accordions: <button data-toggle-type="accordion" data-accordion-target="#content-id">Accordion</button>
 */

// ===========================================
// DEBUG CONFIGURATION
// ===========================================
const TABTOGGLE_DEBUG_MODE = true; // Set to false to disable all debug logging

// Debug utility function for TabToggle
const tabToggleDebug = {
    log: (...args) => {
        if (TABTOGGLE_DEBUG_MODE) {
            // console.log('[TABTOGGLE DEBUG]', ...args);
        }
    },
    error: (...args) => {
        if (TABTOGGLE_DEBUG_MODE) {
            console.error('[TABTOGGLE DEBUG ERROR]', ...args);
        }
    },
    warn: (...args) => {
        if (TABTOGGLE_DEBUG_MODE) {
            console.warn('[TABTOGGLE DEBUG WARN]', ...args);
        }
    },
    info: (...args) => {
        if (TABTOGGLE_DEBUG_MODE) {
            console.info('[TABTOGGLE DEBUG INFO]', ...args);
        }
    }
};

// Prevent double-declaration
if (typeof window.TabToggle === 'undefined') {

class TabToggle {
    constructor(element, options = {}) {
        this.element = element;
        this.config = this.parseConfig();
        this.state = this.initializeState();
        this.isInitialized = false;
        
        this.init();
    }
    
    /**
     * Parse configuration from data attributes (Search.js pattern)
     */
    parseConfig() {
        const dataset = this.element.dataset;
        
        return {
            // Component type
            type: dataset.toggleType || 'accordion',
            
            // Tab configuration
            tabTarget: dataset.tabTarget,
            tabContainer: dataset.tabContainer,
            activeClass: dataset.activeClass || 'border-[#eee651] text-[#333333]',
            inactiveClass: dataset.inactiveClass || 'border-transparent text-gray-500',
            
            // Accordion configuration
            accordionTarget: dataset.accordionTarget,
            accordionStyle: dataset.accordionStyle || 'complex', // 'simple', 'complex', 'database-manager'
            
            // Animation and styling
            animationDuration: parseInt(dataset.animationDuration) || 300,
            hiddenClass: dataset.hiddenClass || 'hidden',
            toggleIconClass: dataset.toggleIconClass || 'rotate-180',
            
            // State management
            defaultOpen: dataset.defaultOpen === 'true',
            
            // Callbacks
            onToggle: dataset.onToggle,
            onChange: dataset.onChange,
            onOpen: dataset.onOpen,
            onClose: dataset.onClose
        };
    }
    
    /**
     * Initialize component state
     */
    initializeState() {
        return {
            isOpen: false,
            accordionStates: new Map(),
            activeTab: null
        };
    }
    
    /**
     * Initialize the component
     */
    init() {
        if (this.isInitialized) return;
        
        if (this.config.type === 'tabs') {
            this.initTabs();
        } else if (this.config.type === 'accordion') {
            this.initAccordion();
        }
        
        this.isInitialized = true;
    }
    
    /**
     * Initialize tab-style toggle functionality
     */
    initTabs() {
        // Find container - support both data attribute and DOM traversal
        const container = this.config.tabContainer ? 
            document.querySelector(this.config.tabContainer) :
            this.element.closest('[data-tab-container]') || this.element.parentElement;
            
        if (!container) {
            tabToggleDebug.error('Tab container not found');
            return;
        }
        
        this.tabContainer = container;
        
        // Set up click handler for this tab button
        this.element.addEventListener('click', (e) => {
            e.preventDefault();
            const targetId = this.element.getAttribute('data-tab-target');
            if (targetId) {
                this.activateTab(targetId, this.element);
            }
        });
        
        // Auto-activate if this is the default tab or first tab
        if (this.config.defaultOpen || this.shouldActivateAsFirstTab()) {
            const targetId = this.element.getAttribute('data-tab-target');
            if (targetId) {
                this.activateTab(targetId, this.element);
            }
        }
    }
    
    /**
     * Check if this should be activated as the first tab
     * Only activates if no hash is present and no tab is already active
     */
    shouldActivateAsFirstTab() {
        if (!this.tabContainer) return false;
        
        // Don't auto-activate if hash navigation is enabled and there's a hash in URL
        if (this.tabContainer.hasAttribute('data-hash-navigation')) {
            const hash = window.location.hash.replace('#', '');
            if (hash) {
                return false; // Hash navigation will handle it
            }
        }
        
        const allTabs = this.tabContainer.querySelectorAll('[data-tab-target]');
        const activeTab = this.tabContainer.querySelector('[data-tab-target].active, [data-tab-target][aria-selected="true"]');
        
        return !activeTab && allTabs[0] === this.element;
    }
    
    /**
     * Activate a specific tab
     */
    activateTab(targetId, activeButton) {
        const container = activeButton.closest('[data-tab-container]') || this.tabContainer;
        
        if (!container) {
            tabToggleDebug.error('Tab button must be inside a [data-tab-container]');
            return;
        }
        
        // Find all tab buttons in this container
        const allButtons = container.querySelectorAll('[data-tab-target]');
        
        // Deactivate all tabs
        allButtons.forEach(btn => {
            const activeClasses = btn.getAttribute('data-active-class') || this.config.activeClass;
            const inactiveClasses = btn.getAttribute('data-inactive-class') || this.config.inactiveClass;
            
            // Remove active classes
            if (activeClasses) {
                btn.classList.remove(...activeClasses.split(' '));
            }
            
            // Add inactive classes
            if (inactiveClasses) {
                btn.classList.add(...inactiveClasses.split(' '));
            }
            
            btn.setAttribute('aria-selected', 'false');
            btn.classList.remove('active');
        });
        
        // Hide all content containers (scoped so compare view cards don't mix)
        allButtons.forEach(btn => {
            const contentId = btn.getAttribute('data-tab-target');
            const content = this.queryTarget(contentId);
            if (content) {
                content.classList.add(this.config.hiddenClass);
            }
        });
        
        // Activate clicked tab
        const activeClasses = activeButton.getAttribute('data-active-class') || this.config.activeClass;
        const inactiveClasses = activeButton.getAttribute('data-inactive-class') || this.config.inactiveClass;
        
        // Remove inactive classes
        if (inactiveClasses) {
            activeButton.classList.remove(...inactiveClasses.split(' '));
        }
        
        // Add active classes
        if (activeClasses) {
            activeButton.classList.add(...activeClasses.split(' '));
        }
        
        activeButton.setAttribute('aria-selected', 'true');
        activeButton.classList.add('active');
        
        // Show target content (scoped so compare view cards don't mix)
        const targetContent = this.queryTarget(targetId);
        if (targetContent) {
            targetContent.classList.remove(this.config.hiddenClass);
        }
        
        // Update state
        this.state.activeTab = targetId;
        
        // Update URL hash if hash navigation is enabled on container
        if (container.hasAttribute('data-hash-navigation')) {
            const tabName = targetId.replace('content-', '');
            if (window.location.hash !== `#${tabName}`) {
                window.history.pushState(null, '', `#${tabName}`);
            }
        }
        
        // Call callbacks
        this.callCallback('onChange', { targetId, activeButton });
        
        // Trigger custom event
        const event = new CustomEvent('tabChanged', {
            detail: { targetId, activeButton }
        });
        document.dispatchEvent(event);
    }
    
    /**
     * Scope for resolving tab/accordion content. In compare view (multiple cards),
     * each card must resolve targets within itself to avoid mixing. Otherwise document.
     */
    getScopeRoot() {
        const card = this.element.closest('.compare-form-container');
        return card || document;
    }

    /**
     * Resolve element by id (tabs) or selector (accordions) within scope so compare view works.
     */
    queryTarget(selectorOrId, scope = this.getScopeRoot()) {
        const selector = selectorOrId.startsWith('#') ? selectorOrId : '#' + selectorOrId;
        if (scope === document) {
            return document.getElementById(selector.slice(1)) || document.querySelector(selector);
        }
        return scope.querySelector(selector);
    }

    /**
     * Initialize accordion functionality with enhanced features
     */
    initAccordion() {
        const targetId = this.getAccordionTargetId();
        
        if (!targetId) {
            tabToggleDebug.error('Accordion target not found for element:', this.element);
            return;
        }
        
        const content = this.queryTarget(targetId);
        
        if (!content) {
            tabToggleDebug.error('Accordion content element not found:', targetId);
            return;
        }
        
        // Detect accordion style based on element classes and attributes
        const accordionStyle = this.detectAccordionStyle(content);
        this.accordionStyle = accordionStyle;
        
        // Store state
        const shouldBeOpen = this.config.defaultOpen || this.element.classList.contains('active');
        this.state.accordionStates.set(targetId, shouldBeOpen);
        
        // Initialize appearance based on style
        this.initializeAccordionByStyle(content, targetId, accordionStyle, shouldBeOpen);
        
        // Set up click handler
        this.element.addEventListener('click', (e) => {
            e.preventDefault();
            this.toggleAccordion(content, targetId);
        });
    }
    
    /**
     * Get accordion target ID supporting standard data attributes
     */
    getAccordionTargetId() {
        const targetFromTarget = this.element.getAttribute('data-accordion-target');
        
        if (targetFromTarget) {
            return targetFromTarget.startsWith('#') ? targetFromTarget : '#' + targetFromTarget;
        }
        
        return null;
    }
    
    /**
     * Detect accordion style based on element classes and attributes
     */
    detectAccordionStyle(target) {
        // Explicit style from data attribute
        if (this.config.accordionStyle && this.config.accordionStyle !== 'complex') {
            return this.config.accordionStyle;
        }
        
        // Database manager style: .patients-content class
        if (target.classList.contains('patients-content')) {
            return 'database-manager';
        }
        
        // Simple style: content-section class
        if (target.classList.contains('content-section')) {
            return 'simple';
        }
        
        // Default complex style
        return 'complex';
    }
    
    /**
     * Initialize accordion by style
     */
    initializeAccordionByStyle(target, targetId, style, shouldBeOpen) {
        const icon = this.getIcon(targetId);
        
        switch (style) {
            case 'database-manager':
                this.initializeDatabaseManagerStyle(target, icon, shouldBeOpen);
                break;
            case 'simple':
                this.initializeSimpleStyle(target, shouldBeOpen);
                break;
            case 'complex':
            default:
                this.initializeComplexStyle(target, icon, shouldBeOpen);
                break;
        }
    }
    
    /**
     * Initialize simple accordion style
     */
    initializeSimpleStyle(target, shouldBeOpen) {
        if (shouldBeOpen) {
            target.classList.remove('hidden');
            this.element.classList.add('active');
        } else {
            target.classList.add('hidden');
            this.element.classList.remove('active');
        }
    }
    
    /**
     * Initialize complex accordion style
     */
    initializeComplexStyle(target, icon, shouldBeOpen) {
        if (shouldBeOpen) {
            target.style.maxHeight = target.scrollHeight + 'px';
            target.style.opacity = '1';
            target.classList.remove('invisible');
        } else {
            target.style.maxHeight = '0';
            target.style.opacity = '0';
            target.classList.add('invisible');
        }
        
        this.setIconRotation(icon, shouldBeOpen);
    }
    
    /**
     * Initialize database manager accordion style
     */
    initializeDatabaseManagerStyle(target, icon, shouldBeOpen) {
        if (shouldBeOpen) {
            target.style.maxHeight = target.scrollHeight + 'px';
            target.style.opacity = '1';
            target.style.visibility = 'visible';
        } else {
            target.style.maxHeight = '0px';
            target.style.opacity = '0';
            target.style.visibility = 'hidden';
        }
        
        this.setIconRotation(icon, shouldBeOpen);
    }
    
    /**
     * Toggle accordion content
     */
    toggleAccordion(content, targetId) {
        const isOpen = this.state.accordionStates.get(targetId);
        
        if (isOpen) {
            this.closeAccordion(content, targetId);
        } else {
            this.openAccordion(content, targetId);
        }
    }
    
    /**
     * Open accordion
     */
    openAccordion(content, targetId) {
        const icon = this.getIcon(targetId);
        
        switch (this.accordionStyle) {
            case 'database-manager':
                this.openDatabaseManagerStyle(content, icon);
                break;
            case 'simple':
                this.openSimpleStyle(content);
                break;
            case 'complex':
            default:
                this.openComplexStyle(content, icon);
                break;
        }
        
        this.state.accordionStates.set(targetId, true);
        this.state.isOpen = true;
        
        // Call callbacks
        this.callCallback('onToggle', true);
        this.callCallback('onOpen', { targetId, content });
        
        // Trigger custom event
        const event = new CustomEvent('accordionToggled', {
            detail: { isOpen: true, content, targetId }
        });
        document.dispatchEvent(event);
    }
    
    /**
     * Close accordion
     */
    closeAccordion(content, targetId) {
        const icon = this.getIcon(targetId);
        
        switch (this.accordionStyle) {
            case 'database-manager':
                this.closeDatabaseManagerStyle(content, icon, targetId);
                break;
            case 'simple':
                this.closeSimpleStyle(content);
                break;
            case 'complex':
            default:
                this.closeComplexStyle(content, icon, targetId);
                break;
        }
        
        this.state.accordionStates.set(targetId, false);
        this.state.isOpen = false;
        
        // Call callbacks
        this.callCallback('onToggle', false);
        this.callCallback('onClose', { targetId, content });
        
        // Trigger custom event
        const event = new CustomEvent('accordionToggled', {
            detail: { isOpen: false, content, targetId }
        });
        document.dispatchEvent(event);
    }
    
    /**
     * Open accordion styles
     */
    openSimpleStyle(target) {
        target.classList.remove('hidden');
        this.element.classList.add('active');
    }
    
    openComplexStyle(target, icon) {
        target.style.maxHeight = target.scrollHeight + 'px';
        target.style.opacity = '1';
        target.classList.remove('invisible');
        this.setIconRotation(icon, true);
    }
    
    openDatabaseManagerStyle(target, icon) {
        target.style.maxHeight = target.scrollHeight + 'px';
        target.style.opacity = '1';
        target.style.visibility = 'visible';
        this.setIconRotation(icon, true);
    }
    
    /**
     * Close accordion styles
     */
    closeSimpleStyle(target) {
        target.classList.add('hidden');
        this.element.classList.remove('active');
    }
    
    closeComplexStyle(target, icon, targetId) {
        target.style.maxHeight = '0';
        target.style.opacity = '0';
        
        // Add invisible class after animation completes
        setTimeout(() => {
            if (!this.state.accordionStates.get(targetId)) {
                target.classList.add('invisible');
            }
        }, this.config.animationDuration);
        
        this.setIconRotation(icon, false);
    }
    
    closeDatabaseManagerStyle(target, icon) {
        target.style.maxHeight = '0px';
        target.style.opacity = '0';
        target.style.visibility = 'hidden';
        this.setIconRotation(icon, false);
    }
    
    /**
     * Enhanced icon handling with multiple detection strategies
     */
    getIcon(targetId) {
        // Try icon in trigger element
        const iconInTrigger = this.element.querySelector('[data-accordion-icon], svg, .icon');
        if (iconInTrigger) return iconInTrigger;
        
        // Fallback to any SVG in the trigger
        return this.element.querySelector('svg');
    }
    
    /**
     * Set icon rotation
     */
    setIconRotation(icon, isOpen) {
        if (!icon) return;
        
        // Remove rotation effect - icon stays in original position
        icon.style.transform = 'rotate(0deg)';
        icon.classList.remove(this.config.toggleIconClass);
    }
    
    /**
     * Call callback function
     */
    callCallback(callbackName, ...args) {
        const callbackFunctionName = this.config[callbackName];
        if (callbackFunctionName && typeof window[callbackFunctionName] === 'function') {
            window[callbackFunctionName](...args);
        }
    }
    
    /**
     * Public API methods
     */
    
    /**
     * Programmatically activate a tab
     */
    activateTabById(targetId) {
        const button = document.querySelector(`[data-tab-target="${targetId}"]`);
        if (button) {
            this.activateTab(targetId, button);
        }
    }
    
    /**
     * Get the currently active tab
     */
    getActiveTab() {
        return this.state.activeTab;
    }
    
    /**
     * Expand accordion by ID (for search integration)
     */
    expandAccordion(targetId) {
        if (!targetId.startsWith('#')) {
            targetId = '#' + targetId;
        }
        
        const content = this.queryTarget(targetId);
        if (content && !this.state.accordionStates.get(targetId)) {
            this.openAccordion(content, targetId);
        }
    }
    
    /**
     * Collapse accordion by ID
     */
    collapseAccordion(targetId) {
        if (!targetId.startsWith('#')) {
            targetId = '#' + targetId;
        }
        
        const content = this.queryTarget(targetId);
        if (content && this.state.accordionStates.get(targetId)) {
            this.closeAccordion(content, targetId);
        }
    }
    
    /**
     * Close all open accordions
     */
    closeAll() {
        this.state.accordionStates.forEach((isOpen, targetId) => {
            if (isOpen) {
                this.collapseAccordion(targetId);
            }
        });
    }
    
    /**
     * Static method to initialize all toggles
     */
    static initializeAll() {
        const instances = [];
        
        // Initialize tab containers with data-tab-container FIRST
        // This ensures tab instances exist before hash navigation runs
        const tabContainers = document.querySelectorAll('[data-tab-container]');
        tabContainers.forEach(container => {
            const tabButtons = container.querySelectorAll('[data-tab-target]');
            tabButtons.forEach(button => {
                if (!button.tabToggleInstance) {
                    button.tabToggleInstance = new TabToggle(button);
                    instances.push(button.tabToggleInstance);
                }
            });
        });
        
        // Initialize hash navigation AFTER tabs are initialized
        // This ensures hash takes precedence over default tab activation
        TabToggle.initializeHashNavigation();
        
        // Initialize accordion elements
        const accordionSelectors = [
            '[data-accordion-trigger][data-accordion-target]', // Standard pattern
            '[data-toggle-type="accordion"]' // Explicit pattern
        ];
        
        accordionSelectors.forEach((selector) => {
            document.querySelectorAll(selector).forEach(element => {
                if (!element.tabToggleInstance) {
                    try {
                        element.tabToggleInstance = new TabToggle(element);
                        instances.push(element.tabToggleInstance);
                    } catch (error) {
                        tabToggleDebug.error('Error initializing element:', element, error);
                    }
                }
            });
        });
        
        // Initialize tab elements not in containers
        document.querySelectorAll('[data-toggle-type="tabs"]').forEach(element => {
            if (!element.tabToggleInstance) {
                element.tabToggleInstance = new TabToggle(element);
                instances.push(element.tabToggleInstance);
            }
        });
        
        return instances;
    }
    
    /**
     * Static method to get instance from element
     */
    static getInstance(element) {
        const el = typeof element === 'string' ? 
            document.getElementById(element) : 
            element;
        
        return el ? el.tabToggleInstance : null;
    }
    
    /**
     * Initialize hash navigation for tab containers that have it enabled
     * Handles initial hash on page load and hashchange events
     */
    static initializeHashNavigation() {
        // Handle hash on page load and hashchange
        const handleHash = () => {
            const hash = window.location.hash.replace('#', '');
            if (!hash) {
                // No hash - activate first tab if no tab is active
                const containers = document.querySelectorAll('[data-tab-container][data-hash-navigation]');
                containers.forEach(container => {
                    const activeTab = container.querySelector('[data-tab-target].active, [data-tab-target][aria-selected="true"]');
                    if (!activeTab) {
                        const firstTab = container.querySelector('[data-tab-target]');
                        if (firstTab) {
                            const instance = TabToggle.getInstance(firstTab);
                            if (instance) {
                                const targetId = firstTab.getAttribute('data-tab-target');
                                if (targetId) {
                                    instance.activateTab(targetId, firstTab);
                                }
                            } else {
                                firstTab.click();
                            }
                        }
                    }
                });
                return;
            }
            
            // Find containers with hash navigation enabled
            const containers = document.querySelectorAll('[data-tab-container][data-hash-navigation]');
            containers.forEach(container => {
                const tabButton = container.querySelector(`[data-tab-target="content-${hash}"]`);
                if (tabButton) {
                    const instance = TabToggle.getInstance(tabButton);
                    if (instance) {
                        instance.activateTab(`content-${hash}`, tabButton);
                    } else {
                        tabButton.click();
                    }
                }
            });
        };
        
        // Handle hash on page load - run synchronously after tabs are initialized
        // Since initializeHashNavigation is called AFTER tabs are initialized in initializeAll(),
        // and initializeAll() is called when DOM is ready, we can call handleHash() immediately
        // This prevents any flash/delay
        handleHash();
        
        // Handle hash changes (for browser back/forward or programmatic hash changes)
        window.addEventListener('hashchange', handleHash);
    }
}

// Auto-initialize on DOM content loaded
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        TabToggle.initializeAll();
    });
} else {
    TabToggle.initializeAll();
}

// Export for global access
window.TabToggle = TabToggle;

// Export for module systems
if (typeof module !== 'undefined' && module.exports) {
    module.exports = TabToggle;
}

} // End of guard condition 