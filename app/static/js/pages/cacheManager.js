/**
 * Cache Manager Page Controller
 * 
 * Handles cache management operations for the admin cache manager page.
 * Follows the same pattern as other page controllers in the app.
 */


class CacheManager {
    constructor() {
        this.isLoading = false;
        this.init();
    }

    init() {
        this.cacheElements();
        this.attachEventListeners();
        this.refreshStats();
        
        // Wait for dropdown component to initialize, then set up additional listeners
        setTimeout(() => {
            this.setupDropdownListeners();
        }, 500);
    }
    
    setupDropdownListeners() {
        // Setup listeners for all dropdowns
        const dropdownWrappers = document.querySelectorAll('[data-dropdown="single"]');
        
        dropdownWrappers.forEach((dropdownWrapper, index) => {
        if (dropdownWrapper && dropdownWrapper.dropdownInstance) {
            // Get the dropdown instance and listen for its events
            const dropdownInstance = dropdownWrapper.dropdownInstance;
            
            // Override the dispatchChangeEvent method to also call our handler
            const originalDispatch = dropdownInstance.dispatchChangeEvent.bind(dropdownInstance);
            dropdownInstance.dispatchChangeEvent = () => {
                originalDispatch();
                    
                    // Determine which dropdown this is and call the appropriate handler
                    const selectElement = dropdownWrapper.querySelector('select');
                    if (selectElement) {
                        if (selectElement.id === 'url-cache-select') {
                            this.handleUrlCacheChange();
                        } else if (selectElement.id === 'component-cache-select') {
                            this.handleComponentCacheChange();
                        }
                    }
            };
        } else {
            // Retry after a bit more time
            setTimeout(() => {
                this.setupDropdownListeners();
            }, 1000);
        }
        });
    }

    setupDirectClickListeners() {
        // Add direct click listeners for dropdown options as fallback
        const dropdownWrappers = document.querySelectorAll('[data-dropdown="single"]');
        
        dropdownWrappers.forEach((dropdownWrapper) => {
            const dropdownOptions = dropdownWrapper.querySelectorAll('.dropdown-options [data-value]');
            const selectElement = dropdownWrapper.querySelector('select');
            
            dropdownOptions.forEach(option => {
                option.addEventListener('click', (event) => {
                    const value = event.target.getAttribute('data-value');
                    
                    // Update the select element
                    if (selectElement) {
                        selectElement.value = value;
                        
                        // Trigger change event
                        selectElement.dispatchEvent(new Event('change', { bubbles: true }));
                        
                        // Close the dropdown
                        const dropdownOptions = dropdownWrapper.querySelector('.dropdown-options');
                        if (dropdownOptions) {
                            dropdownOptions.classList.add('hidden');
                        }
                        
                        // Update the display text
                        const textContent = dropdownWrapper.querySelector('.text-content');
                        if (textContent) {
                            textContent.textContent = event.target.textContent;
                            textContent.classList.remove('text-gray-400');
                        }
                    }
                });
            });
        });
    }

    cacheElements() {
        this.elements = {
            statsContainer: document.getElementById('cache-stats-content'),
            loadingSpinner: document.getElementById('cache-loading'),
            errorContainer: document.getElementById('cache-error'),
            refreshButton: document.getElementById('refresh-cache-stats'),
            clearAllButton: document.getElementById('clear-all-caches'),
            // New URL-based elements
            urlCacheSelect: document.getElementById('url-cache-select'),
            clearUrlButton: document.getElementById('clear-url-cache'),
            // New component-based elements
            componentCacheSelect: document.getElementById('component-cache-select'),
            clearComponentButton: document.getElementById('clear-component-cache')
        };
        
    }

    attachEventListeners() {
        if (this.elements.refreshButton) {
            this.elements.refreshButton.addEventListener('click', () => this.refreshStats());
        }

        if (this.elements.clearAllButton) {
            this.elements.clearAllButton.addEventListener('click', () => this.clearAllCaches());
        }

        // New URL-based cache clearing
        if (this.elements.urlCacheSelect) {
            this.elements.urlCacheSelect.addEventListener('change', () => this.handleUrlCacheChange());
        }

        if (this.elements.clearUrlButton) {
            this.elements.clearUrlButton.addEventListener('click', () => this.clearUrlCache());
        }

        // New component-based cache clearing
        if (this.elements.componentCacheSelect) {
            this.elements.componentCacheSelect.addEventListener('change', () => this.handleComponentCacheChange());
        }

        if (this.elements.clearComponentButton) {
            this.elements.clearComponentButton.addEventListener('click', () => this.clearComponentCache());
        }

        // Setup dropdown listeners for both new dropdowns
        this.setupDropdownListeners();
        
        // Add direct click listeners as fallback
        this.setupDirectClickListeners();
    }

    showLoading() {
        this.isLoading = true;
        if (this.elements.loadingSpinner) {
            this.elements.loadingSpinner.classList.remove('hidden');
        }
        if (this.elements.statsContainer) {
            this.elements.statsContainer.classList.add('opacity-50');
        }
        if (this.elements.errorContainer) {
            this.elements.errorContainer.classList.add('hidden');
        }
    }

    hideLoading() {
        this.isLoading = false;
        if (this.elements.loadingSpinner) {
            this.elements.loadingSpinner.classList.add('hidden');
        }
        if (this.elements.statsContainer) {
            this.elements.statsContainer.classList.remove('opacity-50');
        }
    }

    showError(message) {
        if (this.elements.errorContainer) {
            this.elements.errorContainer.textContent = message;
            this.elements.errorContainer.classList.remove('hidden');
        }
    }

    setButtonLoading(button, isLoading) {
        if (!button) return;

        if (isLoading) {
            button.disabled = true;
            button.classList.add('opacity-50', 'cursor-not-allowed');
            
            if (!button.dataset.originalText) {
                button.dataset.originalText = button.textContent;
            }
            button.textContent = 'Processando...';
        } else {
            button.disabled = false;
            button.classList.remove('opacity-50', 'cursor-not-allowed');
            
            if (button.dataset.originalText) {
                button.textContent = button.dataset.originalText;
            }
        }
    }

    showSuccessToast(message) {
        // Use the app's standard FlashDisplay system
        if (window.FlashDisplay) {
            window.FlashDisplay.show(message, 'success');
            // Scroll to top to show the message
            window.scrollTo({ top: 0, behavior: 'smooth' });
        } else if (window.flashMessagesInstance) {
            window.flashMessagesInstance.addFlashMessage(message, 'success');
            // Scroll to top to show the message
            window.scrollTo({ top: 0, behavior: 'smooth' });
        } else {
            console.error('No flash message system available');
        }
    }

    showErrorToast(message) {
        // Use the app's standard FlashDisplay system
        if (window.FlashDisplay) {
            window.FlashDisplay.show(message, 'error');
            // Scroll to top to show the message
            window.scrollTo({ top: 0, behavior: 'smooth' });
        } else if (window.flashMessagesInstance) {
            window.flashMessagesInstance.addFlashMessage(message, 'error');
            // Scroll to top to show the message
            window.scrollTo({ top: 0, behavior: 'smooth' });
        } else {
            console.error('No flash message system available');
        }
    }

    async refreshStats() {
        if (this.isLoading) return;

        this.showLoading();

        try {
            // Add cache-busting parameter
            const timestamp = Date.now();
            const response = await fetch(`/admin/cache/stats?_t=${timestamp}`, {
                method: 'GET',
                headers: {
                    'Content-Type': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest',
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache'
                },
                credentials: 'same-origin'
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            const data = await response.json();
            
            if (!data.success) {
                const userMessage = data.message || 'Erro ao carregar estatísticas';
                throw Object.assign(new Error(userMessage), { userMessage });
            }

            this.renderStats(data.stats);
        } catch (error) {
            console.error('Error loading cache stats:', error);
            this.showError(error.userMessage
                ? `Erro ao carregar estatísticas: ${error.userMessage}`
                : 'Não foi possível concluir a operação. Tente novamente.');
        } finally {
            this.hideLoading();
        }
    }

    renderStats(stats) {
        if (!this.elements.statsContainer || !stats) return;

        if (stats.error) {
            this.elements.statsContainer.innerHTML = `
                <div class="text-yellow-600 text-sm">
                    <p class="font-medium">⚠️ Estatísticas limitadas</p>
                    <p class="mt-1">${stats.error}</p>
                </div>
            `;
            return;
        }

        const typeInfo = this.getCacheTypeInfo(stats.cache_type);

        this.elements.statsContainer.innerHTML = `
            <div class="grid grid-cols-2 md:grid-cols-3 gap-4">
                <div>
                    <p class="text-xs text-gray-500 uppercase">Tipo</p>
                    <p class="text-sm font-medium ${typeInfo.class}">${typeInfo.icon} ${typeInfo.label}</p>
                </div>
                <div>
                    <p class="text-xs text-gray-500 uppercase">Memória Usada</p>
                    <p class="text-sm font-medium text-gray-900">${stats.memory_used_mb ? `${stats.memory_used_mb} MB` : 'N/A'}</p>
                </div>
                <div>
                    <p class="text-xs text-gray-500 uppercase">Pico de Memória</p>
                    <p class="text-sm font-medium text-gray-900">${stats.memory_peak_mb ? `${stats.memory_peak_mb} MB` : 'N/A'}</p>
                </div>
                <div>
                    <p class="text-xs text-gray-500 uppercase">Chaves</p>
                    <p class="text-sm font-medium text-gray-900">${stats.keys_count || 0}</p>
                </div>
                <div>
                    <p class="text-xs text-gray-500 uppercase">Uptime</p>
                    <p class="text-sm font-medium text-gray-900">${stats.uptime_hours ? `${stats.uptime_hours} horas` : 'N/A'}</p>
                </div>
                <div>
                    <p class="text-xs text-gray-500 uppercase">Última Atualização</p>
                    <p class="text-sm font-medium text-gray-900">${new Date().toLocaleTimeString('pt-BR')}</p>
                </div>
            </div>
        `;
    }

    getCacheTypeInfo(cacheType) {
        const types = {
            'RedisCache': { 
                icon: '🔴', 
                class: 'text-red-600',
                label: 'Redis'
            },
            'SimpleCache': { 
                icon: '📦', 
                class: 'text-gray-600',
                label: 'Simple'
            },
            'FileSystemCache': { 
                icon: '📁', 
                class: 'text-blue-600',
                label: 'FileSystem'
            },
            'MemcachedCache': { 
                icon: '💾', 
                class: 'text-purple-600',
                label: 'Memcached'
            }
        };

        // Handle undefined, null, or empty cacheType
        if (!cacheType) {
            return { 
                icon: '❓', 
                class: 'text-gray-400',
                label: 'Unknown'
            };
        }

        return types[cacheType] || { 
            icon: '❓', 
            class: 'text-gray-400',
            label: cacheType || 'Unknown'
        };
    }


    // ============================================================================
    // NEW URL-BASED CACHE CLEARING METHODS
    // ============================================================================
    
    handleUrlCacheChange() {
        const selectedUrl = this.elements.urlCacheSelect.value;
        const clearButton = this.elements.clearUrlButton;
        const descriptionDiv = document.getElementById('url-cache-description');
        const titleElement = document.getElementById('url-cache-description-title');
        const detailsElement = document.getElementById('url-cache-description-details');
        
        if (selectedUrl && selectedUrl !== '') {
            clearButton.disabled = false;
            clearButton.classList.remove('opacity-50', 'cursor-not-allowed', 'bg-gray-300');
            clearButton.classList.add('bg-[#eee651]');
            
            // Show description
            if (descriptionDiv && titleElement && detailsElement) {
                const urlInfo = this.getUrlCacheInfo(selectedUrl);
                titleElement.textContent = urlInfo.title;
                detailsElement.textContent = urlInfo.description;
                descriptionDiv.classList.remove('hidden');
            }
        } else {
            clearButton.disabled = true;
            clearButton.classList.add('opacity-50', 'cursor-not-allowed', 'bg-gray-300');
            clearButton.classList.remove('bg-[#eee651]');
            
            // Hide description
            if (descriptionDiv) {
                descriptionDiv.classList.add('hidden');
            }
        }
    }

    async clearUrlCache() {
        const selectedUrl = this.elements.urlCacheSelect.value;
        
        if (!selectedUrl) {
            this.showErrorToast('Por favor, selecione uma página para limpar o cache');
            return;
        }

        this.setButtonLoading(this.elements.clearUrlButton, true);

        try {
            const timestamp = Date.now();
            const endpoint = `/admin/cache/clear/url${selectedUrl}?_t=${timestamp}`;
            const response = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content,
                    'X-Requested-With': 'XMLHttpRequest',
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache'
                },
                credentials: 'same-origin'
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            const data = await response.json();
            
            if (!data.success) {
                const userMessage = data.message || 'Erro ao limpar cache da página';
                throw Object.assign(new Error(userMessage), { userMessage });
            }

            this.showSuccessToast(data.message);
            await this.refreshStats();
            
            // Reset selection after successful clear
            this.elements.urlCacheSelect.value = '';
            this.handleUrlCacheChange();
            
        } catch (error) {
            console.error('Error clearing URL cache:', error);
            this.showErrorToast(error.userMessage
                ? `Erro: ${error.userMessage}`
                : 'Não foi possível concluir a operação. Tente novamente.');
        } finally {
            this.setButtonLoading(this.elements.clearUrlButton, false);
        }
    }

    getUrlCacheInfo(urlPath) {
        const urlInfo = {
            '/admin/database-manager': {
                title: 'Limpar cache do Database Manager',
                description: 'Limpa todos os caches relacionados ao gerenciador de banco de dados (/admin/database-manager): listas de membros, usuários, contadores e estatísticas.'
            }
        };
        
        return urlInfo[urlPath] || {
            title: 'Limpar cache da página',
            description: `Limpa todos os caches relacionados à página ${urlPath}.`
        };
    }

    // ============================================================================
    // NEW COMPONENT-BASED CACHE CLEARING METHODS
    // ============================================================================
    
    handleComponentCacheChange() {
        const selectedComponent = this.elements.componentCacheSelect.value;
        const clearButton = this.elements.clearComponentButton;
        
        if (selectedComponent && selectedComponent !== '') {
            clearButton.disabled = false;
            clearButton.classList.remove('opacity-50', 'cursor-not-allowed', 'bg-gray-300');
            clearButton.classList.add('bg-[#eee651]');
        } else {
            clearButton.disabled = true;
            clearButton.classList.add('opacity-50', 'cursor-not-allowed', 'bg-gray-300');
            clearButton.classList.remove('bg-[#eee651]');
        }
    }

    async clearComponentCache() {
        const selectedComponent = this.elements.componentCacheSelect.value;
        
        if (!selectedComponent) {
            this.showErrorToast('Por favor, selecione um componente para limpar o cache');
            return;
        }

        this.setButtonLoading(this.elements.clearComponentButton, true);

        try {
            const timestamp = Date.now();
            const endpoint = `/admin/cache/clear/component/${selectedComponent}?_t=${timestamp}`;
            const response = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content,
                    'X-Requested-With': 'XMLHttpRequest',
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache'
                },
                credentials: 'same-origin'
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            const data = await response.json();
            
            if (!data.success) {
                const userMessage = data.message || 'Erro ao limpar cache do componente';
                throw Object.assign(new Error(userMessage), { userMessage });
            }

            this.showSuccessToast(data.message);
            await this.refreshStats();
            
            // Reset selection after successful clear
            this.elements.componentCacheSelect.value = '';
            this.handleComponentCacheChange();
            
        } catch (error) {
            console.error('Error clearing component cache:', error);
            this.showErrorToast(error.userMessage
                ? `Erro: ${error.userMessage}`
                : 'Não foi possível concluir a operação. Tente novamente.');
        } finally {
            this.setButtonLoading(this.elements.clearComponentButton, false);
        }
    }


    async clearAllCaches() {
        // Use modal instead of confirm - wait for Modal to be available
        let modal = window.Modal;
        if (!modal) {
            // Wait for Modal to be initialized (modules load asynchronously)
            await new Promise((resolve) => {
                const checkModal = setInterval(() => {
                    if (window.Modal) {
                        clearInterval(checkModal);
                        modal = window.Modal;
                        resolve();
                    }
                }, 50);
                // Timeout after 2 seconds
                setTimeout(() => {
                    clearInterval(checkModal);
                    if (!window.Modal) {
                        console.error('CacheManager: Modal not available after timeout');
                    }
                    resolve();
                }, 2000);
            });
        }
        
        if (!modal) {
            console.error('CacheManager: Modal not available');
            return;
        }
        
        modal.show({
            title: 'Limpar Todos os Caches',
            description: 'Tem certeza que deseja limpar TODOS os caches do site?',
            confirmText: 'Limpar Caches',
            confirmClass: 'px-4 py-2 bg-orange-500 hover:bg-orange-600 text-white rounded-lg text-sm',
            iconColor: 'orange',
            iconType: 'warning',
            warningText: 'Esta ação afetará todos os usuários e pode causar lentidão temporária no sistema.',
            warningColor: 'orange',
            onConfirm: () => {
                this.executeClearAllCaches();
                return true;
            }
        });
    }
    
    async executeClearAllCaches() {
        this.setButtonLoading(this.elements.clearAllButton, true);

        try {
            // Add cache-busting parameter
            const timestamp = Date.now();
            const response = await fetch(`/admin/cache/clear/all?_t=${timestamp}`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content,
                    'X-Requested-With': 'XMLHttpRequest',
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache'
                },
                credentials: 'same-origin'
            });

            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }

            const data = await response.json();
            
            if (!data.success) {
                const userMessage = data.message || 'Erro ao limpar caches';
                throw Object.assign(new Error(userMessage), { userMessage });
            }

            this.showSuccessToast(data.message);
            await this.refreshStats();
            
            // Force refresh any cached data on the page
            this.forceRefreshPageData();
        } catch (error) {
            console.error('Error clearing all caches:', error);
            this.showErrorToast(error.userMessage
                ? `Erro: ${error.userMessage}`
                : 'Não foi possível concluir a operação. Tente novamente.');
        } finally {
            this.setButtonLoading(this.elements.clearAllButton, false);
        }
    }


    
    forceRefreshPageData() {
        const debugLog = window.debugLogger && window.debugLogger.log ? (...a) => window.debugLogger.log(...a) : () => {};
        debugLog('Forcing refresh of page data...');
        
        // Dispatch a custom event that other components can listen to
        const refreshEvent = new CustomEvent('cacheCleared', {
            detail: {
                timestamp: Date.now(),
                message: 'Cache cleared - refreshing data'
            }
        });
        document.dispatchEvent(refreshEvent);
        
        // If we're on a page with data that might be cached, trigger a refresh
        if (window.location.pathname.includes('/admin/database-manager')) {
            // Refresh the page to get fresh data
            setTimeout(() => {
                window.location.reload();
            }, 1000);
        }
    }
}

// Global cache-busting utility
window.CacheBuster = {
    // Add timestamp to any URL to prevent caching
    addTimestamp: function(url) {
        const separator = url.includes('?') ? '&' : '?';
        return `${url}${separator}_t=${Date.now()}`;
    },
    
    // Get cache-busting headers for fetch requests
    getHeaders: function() {
        return {
            'Cache-Control': 'no-cache, no-store, must-revalidate',
            'Pragma': 'no-cache',
            'X-Requested-With': 'XMLHttpRequest'
        };
    },
    
    // Force refresh any cached data
    forceRefresh: function() {
        // Dispatch global cache cleared event
        const event = new CustomEvent('globalCacheCleared', {
            detail: { timestamp: Date.now() }
        });
        document.dispatchEvent(event);
        
        // Clear any localStorage/sessionStorage if needed
        // localStorage.removeItem('cached_data');
        // sessionStorage.removeItem('cached_data');
    }
};

// Initialize when DOM is ready
if (document.readyState === 'loading') {
    // DOM is still loading, wait for DOMContentLoaded
document.addEventListener('DOMContentLoaded', () => {
    new CacheManager();
});
} else {
    // DOM is already loaded, initialize immediately
    new CacheManager();
}

