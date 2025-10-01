/**
 * MobileMenu Component
 * Handles mobile navigation menu toggle functionality
 * Auto-initializes on page load
 */
class MobileMenu {
    constructor() {
        this.menuButton = document.getElementById('mobile-menu-button');
        this.mobileMenu = document.getElementById('mobile-menu');
        this.menuClosedIcon = document.getElementById('menu-closed-icon');
        this.menuOpenIcon = document.getElementById('menu-open-icon');
        
        this.init();
    }

    /**
     * Initialize the mobile menu functionality
     */
    init() {
        // Only initialize if both required elements exist
        if (!this.menuButton || !this.mobileMenu) {
            return;
        }

        this.setupEventListeners();
        this.setupOutsideClickHandler();
    }

    /**
     * Set up event listeners for menu interactions
     */
    setupEventListeners() {
        this.menuButton.addEventListener('click', (e) => {
            e.stopPropagation();
            this.toggleMenu();
        });

        // Close menu when clicking on menu links (mobile navigation)
        this.mobileMenu.addEventListener('click', (e) => {
            // Close menu if clicking on a navigation link
            if (e.target.tagName === 'A' && !e.target.closest('button')) {
                this.closeMenu();
            }
        });
    }

    /**
     * Set up outside click handler to close menu
     */
    setupOutsideClickHandler() {
        document.addEventListener('click', (e) => {
            // Close menu if clicking outside of it and it's currently open
            if (!this.isMenuOpen()) return;
            
            if (!this.menuButton.contains(e.target) && !this.mobileMenu.contains(e.target)) {
                this.closeMenu();
            }
        });

        // Close menu on escape key
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && this.isMenuOpen()) {
                this.closeMenu();
                this.menuButton.focus(); // Return focus to menu button
            }
        });
    }

    /**
     * Toggle the mobile menu open/closed
     */
    toggleMenu() {
        const isCurrentlyOpen = this.isMenuOpen();
        
        if (isCurrentlyOpen) {
            this.closeMenu();
        } else {
            this.openMenu();
        }
    }

    /**
     * Open the mobile menu
     */
    openMenu() {
        this.menuButton.setAttribute('aria-expanded', 'true');
        this.mobileMenu.classList.remove('hidden');
        
        if (this.menuClosedIcon) {
            this.menuClosedIcon.classList.add('hidden');
        }
        
        if (this.menuOpenIcon) {
            this.menuOpenIcon.classList.remove('hidden');
        }

        // Prevent body scroll when menu is open (optional enhancement)
        document.body.style.overflow = 'hidden';
    }

    /**
     * Close the mobile menu
     */
    closeMenu() {
        this.menuButton.setAttribute('aria-expanded', 'false');
        this.mobileMenu.classList.add('hidden');
        
        if (this.menuClosedIcon) {
            this.menuClosedIcon.classList.remove('hidden');
        }
        
        if (this.menuOpenIcon) {
            this.menuOpenIcon.classList.add('hidden');
        }

        // Restore body scroll
        document.body.style.overflow = '';
    }

    /**
     * Check if menu is currently open
     * @returns {boolean}
     */
    isMenuOpen() {
        return this.menuButton.getAttribute('aria-expanded') === 'true';
    }

    /**
     * Get current menu state
     * @returns {Object} Current state information
     */
    getState() {
        return {
            isOpen: this.isMenuOpen(),
            hasElements: !!(this.menuButton && this.mobileMenu)
        };
    }

    /**
     * Auto-initialize for all MobileMenu instances on the page
     */
    static autoInit() {
        // Only create one instance since there should only be one mobile menu
        if (!window.mobileMenuInstance) {
            window.mobileMenuInstance = new MobileMenu();
        }
        return window.mobileMenuInstance;
    }
}

// Auto-initialize when DOM is ready
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        MobileMenu.autoInit();
    });
} else {
    MobileMenu.autoInit();
}

// Export for module usage
if (typeof module !== 'undefined' && module.exports) {
    module.exports = MobileMenu;
}

// Make available globally
window.MobileMenu = MobileMenu; 