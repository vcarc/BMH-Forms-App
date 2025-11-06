// Optimized Time-based greeting and icon management
// Now handles only smooth transitions between time periods
// Server-side rendering provides correct initial content (no more flickering)
class TimeBasedGreeting {
    constructor() {
        this.currentPeriod = null;
        this.timeoutId = null;
        this.cachedElements = {};
        this.isInitialized = false;
        
        // Only initialize if needed elements exist
        this.lazyInit();
    }

    // Lazy initialization - only run if greeting/icon elements exist
    lazyInit() {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', () => this.checkAndInit());
        } else {
            this.checkAndInit();
        }
    }

    // Check if we need to run and initialize only if necessary
    checkAndInit() {
        // Only initialize if we have greeting or icon elements
        const hasGreetingElements = document.getElementById('time-greeting') || 
                                   document.getElementById('mobile-time-greeting') ||
                                   document.getElementById('home-time-greeting');
        const hasIconElement = document.getElementById('timeIcon');
        
        if (hasGreetingElements || hasIconElement) {
            this.setup();
        }
        // If no elements found, don't initialize - saves resources
    }

    // Cache DOM elements to avoid repeated queries
    cacheElements() {
        this.cachedElements = {
            desktopGreeting: document.getElementById('time-greeting'),
            mobileGreeting: document.getElementById('mobile-time-greeting'),
            homeGreeting: document.getElementById('home-time-greeting'),
            timeIcon: document.getElementById('timeIcon')
        };
    }

    // Get current time period - cache result to avoid redundant calculations
    getTimePeriod() {
        if (this.cachedTimePeriod && this.lastCalculated && 
            Date.now() - this.lastCalculated < 60000) { // Cache for 1 minute
            return this.cachedTimePeriod;
        }

        // Use TimeService for consistent time handling
        const currentHour = window.timeService ? 
            window.timeService.getCurrentTime().getHours() : 
            new Date().getHours();
        
        let result;
        if (currentHour >= 18 || currentHour < 6) {
            result = {
                period: "night",
                greeting: "Boa noite",
                icon: {
                    src: "/static/images/greetings/moon-icon.png",
                    alt: "Moon Icon"
                }
            };
        } else if (currentHour >= 12) {
            result = {
                period: "afternoon", 
                greeting: "Boa tarde",
                icon: {
                    src: "/static/images/greetings/sun-clouds-icon.png",
                    alt: "Sun with Clouds Icon"
                }
            };
        } else {
            result = {
                period: "morning",
                greeting: "Bom dia",
                icon: {
                    src: "/static/images/greetings/sun-icon.png", 
                    alt: "Sun Icon"
                }
            };
        }

        // Cache the result
        this.cachedTimePeriod = result;
        this.lastCalculated = Date.now();
        return result;
    }

    // Update greeting text elements (only if they exist)
    // Note: Server-side rendering now provides correct initial content
    updateGreeting(userName) {
        const timeData = this.getTimePeriod();
        const greetingText = `${timeData.greeting}, ${userName}!`;

        // Use cached elements - no need to set visibility (server renders correctly)
        if (this.cachedElements.desktopGreeting) {
            this.cachedElements.desktopGreeting.textContent = greetingText;
        }

        if (this.cachedElements.mobileGreeting) {
            this.cachedElements.mobileGreeting.textContent = greetingText;
        }

        if (this.cachedElements.homeGreeting) {
            this.cachedElements.homeGreeting.textContent = greetingText;
        }
    }

    // Update icon element (only if it exists)
    updateIcon(animate = false) {
        if (!this.cachedElements.timeIcon) return;

        const timeData = this.getTimePeriod();
        
        if (animate) {
            // Remove existing icon with animation
            const existingImg = this.cachedElements.timeIcon.querySelector('img');
            if (existingImg) {
                existingImg.classList.add('exit');
                setTimeout(() => {
                    existingImg.remove();
                }, 1000);
            }
            
            // Add new icon with animation
            const iconHtml = `<img src="${timeData.icon.src}" alt="${timeData.icon.alt}" class="w-auto">`;
            this.cachedElements.timeIcon.insertAdjacentHTML('beforeend', iconHtml);
            
            const newImg = this.cachedElements.timeIcon.querySelector('img:not(.exit)');
            if (newImg) {
                newImg.onload = function() {
                    setTimeout(() => {
                        newImg.classList.add('visible');
                    }, 50);
                };
            }
        } else {
            // Initial load - no animation
            const iconHtml = `<img src="${timeData.icon.src}" alt="${timeData.icon.alt}" class="w-auto visible">`;
            this.cachedElements.timeIcon.innerHTML = iconHtml;
        }
    }

    // More efficient scheduling using precise timing
    scheduleNextUpdate() {
        // Clear any existing timeout
        if (this.timeoutId) {
            clearTimeout(this.timeoutId);
        }

        // Use TimeService for consistent time handling
        const now = window.timeService ? 
            window.timeService.getCurrentTime() : 
            new Date();
        const currentHour = now.getHours();
        let nextChangeHour;
        
        if (currentHour >= 18 || currentHour < 6) {
            nextChangeHour = 6; // Night -> Morning
        } else if (currentHour >= 12) {
            nextChangeHour = 18; // Afternoon -> Night
        } else {
            nextChangeHour = 12; // Morning -> Afternoon
        }
        
        // Calculate next change time using TimeService
        const nextChange = window.timeService ? 
            new Date(window.timeService.getCurrentTime().getTime()) : 
            new Date();
        if (currentHour >= nextChangeHour && nextChangeHour !== 6) {
            nextChange.setDate(nextChange.getDate() + 1);
        }
        nextChange.setHours(nextChangeHour, 0, 0, 0);
        
        const timeUntilChange = nextChange - now;
        
        // Schedule the update
        this.timeoutId = setTimeout(() => {
            // Clear cache before checking
            this.cachedTimePeriod = null;
            
            const newTimeData = this.getTimePeriod();
            if (newTimeData.period !== this.currentPeriod) {
                // Update both greeting and icon with smooth transitions
                const userName = window.timeGreetingUserName || 'Usuário';
                this.updateGreeting(userName);
                this.updateIcon(true);
                this.currentPeriod = newTimeData.period;
            }
            this.scheduleNextUpdate(); // Schedule next update
        }, timeUntilChange);
    }

    // Setup function with proper initialization
    setup() {
        if (this.isInitialized) return; // Prevent double initialization
        
        // Wait for TimeService to be available if it exists
        if (window.timeService === undefined) {
            // TimeService not loaded yet, wait a bit and retry
            setTimeout(() => this.setup(), 100);
            return;
        }
        
        // Cache DOM elements
        this.cacheElements();
        
        // Get user name from global variable set by server
        const userName = window.timeGreetingUserName || 'Usuário';
        
        // Get current time period (server already rendered correct content)
        const initialTimeData = this.getTimePeriod();
        this.currentPeriod = initialTimeData.period;
        
        // No need to update initially - server rendered correct content
        // Only schedule future updates for smooth transitions
        this.scheduleNextUpdate();
        
        // Setup cleanup on page unload
        window.addEventListener('beforeunload', () => this.cleanup());
        
        this.isInitialized = true;
    }

    // Cleanup method to prevent memory leaks
    cleanup() {
        if (this.timeoutId) {
            clearTimeout(this.timeoutId);
            this.timeoutId = null;
        }
        this.cachedElements = {};
        this.cachedTimePeriod = null;
    }
}

// Create instance only when needed (lazy initialization)
// The class will self-check if initialization is needed
if (typeof window !== 'undefined') {
    window.timeBasedGreeting = new TimeBasedGreeting();
} 