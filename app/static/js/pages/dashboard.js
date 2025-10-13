/**
 * Dashboard Page JavaScript
 * Handles dashboard-specific functionality including filters, modals, and auto-submit
 * Follows the established app architecture pattern with proper separation of concerns
 */

class DashboardManager {
    constructor() {
        this.submitTimeout = null;
        this.config = {
            debounceDelay: 150,
            initDelay: 100,
            urls: {
                index: window.dashboardIndexUrl || '/dashboard',
                deleteResult: window.deleteResultUrl || '/results/SHORT_ID_PLACEHOLDER/excluir',
                cancelForm: window.cancelFormUrl || '/forms_management/cancelar/0'
            }
        };
        
        this.init();
    }

    /**
     * Initialize all dashboard functionality
     */
    init() {
        this.setupFilterAutoSubmit();
        this.setupClearFiltersButton();
        this.setupClearPatientSearch();
        this.updateFilterCount();
        this.initializeModals();
        this.setupDeleteButtons();
    }

    /**
     * Setup auto-submit functionality for filter changes with debouncing
     */
    setupFilterAutoSubmit() {
        // Wait for Dropdown components to initialize
        setTimeout(() => {
            const filterSelects = document.querySelectorAll('#filter-form select');
            
            filterSelects.forEach(select => {
                select.addEventListener('change', () => {
                    this.debouncedSubmit();
                });
            });
        }, this.config.initDelay);
    }

    /**
     * Debounced submit to prevent rapid form submissions
     */
    debouncedSubmit() {
        clearTimeout(this.submitTimeout);
        this.submitTimeout = setTimeout(() => {
            this.updateFilterCount();
            document.getElementById('filter-form').submit();
        }, this.config.debounceDelay);
    }

    /**
     * Setup clear filters button functionality
     */
    setupClearFiltersButton() {
        const clearButton = document.getElementById('clear-filters');
        if (clearButton) {
            clearButton.addEventListener('click', (e) => {
                e.stopPropagation(); // Prevent accordion toggle
                this.clearAllFilters();
            });
        }
    }

    /**
     * Setup clear patient search button functionality
     */
    setupClearPatientSearch() {
        const clearPatientButton = document.getElementById('clear-patient-search');
        if (clearPatientButton) {
            clearPatientButton.addEventListener('click', (e) => {
                e.preventDefault();
                e.stopPropagation();
                this.clearPatientSearch();
            });
        }
    }

    /**
     * Clear all filters by navigating to clean dashboard
     */
    clearAllFilters() {
        window.location.href = this.config.urls.index;
    }

    /**
     * Clear patient search and redirect to clean dashboard
     */
    clearPatientSearch() {
        // Get the current URL and remove the patient_id parameter
        const url = new URL(window.location);
        url.searchParams.delete('patient_id');
        
        // Navigate to the clean URL
        window.location.href = url.toString();
    }

    /**
     * Update filter count display and clear button visibility
     */
    updateFilterCount() {
        const filterCount = document.getElementById('filter-count');
        const clearButton = document.getElementById('clear-filters');
        
        if (!filterCount || !clearButton) return;
        
        const activeFilters = this.getActiveFiltersCount();
        
        if (activeFilters > 0) {
            filterCount.textContent = `(${activeFilters} ativo${activeFilters > 1 ? 's' : ''})`;
            clearButton.classList.remove('hidden');
        } else {
            filterCount.textContent = '';
            clearButton.classList.add('hidden');
        }
    }

    /**
     * Count active filters
     */
    getActiveFiltersCount() {
        let count = 0;
        
        const filters = [
            { id: 'patient_id', hasValue: (el) => el?.value },
            { id: 'form_name', hasValue: (el) => el?.value },
            { id: 'date_range', hasValue: (el) => el?.value !== 'all' },
            { id: 'status', hasValue: (el) => el?.value }
        ];
        
        filters.forEach(filter => {
            const element = document.getElementById(filter.id);
            if (filter.hasValue(element)) count++;
        });
        
        return count;
    }

    /**
     * Initialize Modal.js event delegation
     */
    initializeModals() {
        // // console.log('Dashboard: initializeModals called');
        // // console.log('Dashboard: window.Modal exists:', !!window.Modal);
        // // console.log('Dashboard: Modal.initEventDelegation exists:', !!(window.Modal && Modal.initEventDelegation));
        // // console.log('Dashboard: Modal.showCancelFormModal exists:', !!(window.Modal && Modal.showCancelFormModal));
        // // console.log('Dashboard: window.cancelFormUrl:', window.cancelFormUrl);
        
        if (window.Modal && Modal.initEventDelegation) {
            Modal.initEventDelegation();
            // // console.log('Dashboard: Modal event delegation initialized');
        } else {
            // console.error('Dashboard: Modal or initEventDelegation not available');
            // console.error('Dashboard: Available window properties:', Object.getOwnPropertyNames(window).filter(name => name.toLowerCase().includes('modal')));
        }
    }

    /**
     * Setup delete buttons with short_id replacement
     */
    setupDeleteButtons() {
        document.addEventListener('click', (e) => {
            if (e.target.matches('[data-delete-result]')) {
                e.preventDefault();
                const shortId = e.target.getAttribute('data-delete-result');
                const deleteUrl = this.config.urls.deleteResult.replace('SHORT_ID_PLACEHOLDER', shortId);
                
                if (confirm('Tem certeza que deseja excluir este resultado?')) {
                    fetch(deleteUrl, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                        }
                    })
                    .then(response => response.json())
                    .then(data => {
                        if (data.success) {
                            window.location.reload();
                        } else {
                            alert('Erro ao excluir: ' + data.error);
                        }
                    })
                    .catch(error => {
                        // console.error('Error:', error);
                        alert('Erro ao excluir resultado');
                    });
                }
            }
        });
    }
}

// Initialize dashboard when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
    // // console.log('Dashboard: DOM loaded, initializing DashboardManager');
    // // console.log('Dashboard: Available scripts loaded:', {
    //     'Modal': !!window.Modal,
    //     'ModalDelete': !!window.ModalDelete,
    //     'ModalCancel': !!window.ModalCancel,
    //     'cancelFormUrl': window.cancelFormUrl
    // });
    new DashboardManager();
}); 