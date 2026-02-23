/**
 * CountdownTimer Component
 * 
 * A reusable countdown timer component that can be used anywhere in the application.
 * Updates a target element with a countdown timer that decrements every second.
 * 
 * @example
 * const timer = new CountdownTimer(element, 5, 30, {
 *   format: (m, s) => `${m}m ${s}s`,
 *   onComplete: () => console.log('Done!')
 * });
 */
export class CountdownTimer {
    /**
     * @param {HTMLElement} element - The element to update with countdown text
     * @param {number} initialMinutes - Initial minutes
     * @param {number} initialSeconds - Initial seconds
     * @param {Object} options - Configuration options
     * @param {Function} options.format - Custom format function (minutes, seconds) => string
     * @param {Function} options.onComplete - Callback when countdown reaches zero
     * @param {Function} options.onTick - Callback on each tick (minutes, seconds) => void
     */
    constructor(element, initialMinutes = 0, initialSeconds = 0, options = {}) {
        if (!element) {
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('CountdownTimer: No element provided');
            return;
        }

        this.element = element;
        this.remainingMinutes = parseInt(initialMinutes) || 0;
        this.remainingSeconds = parseInt(initialSeconds) || 0;
        this.timer = null;
        this.isRunning = false;

        // Options with defaults
        this.options = {
            format: (m, s) => {
                // Default format: MM:SS
                return m + ':' + String(s).padStart(2, '0');
            },
            onComplete: null,
            onTick: null,
            ...options
        };

        // Store initial values for potential reset
        this.initialMinutes = this.remainingMinutes;
        this.initialSeconds = this.remainingSeconds;
    }

    /**
     * Start the countdown timer
     */
    start() {
        if (this.isRunning) {
            return; // Already running
        }

        if (this.remainingMinutes === 0 && this.remainingSeconds === 0) {
            // Already at zero, trigger complete callback
            if (this.options.onComplete) {
                this.options.onComplete();
            }
            return;
        }

        this.isRunning = true;
        this.update();
        this.timer = setInterval(() => this.update(), 1000);
    }

    /**
     * Stop the countdown timer
     */
    stop() {
        if (this.timer) {
            clearInterval(this.timer);
            this.timer = null;
        }
        this.isRunning = false;
    }

    /**
     * Reset the countdown to initial values
     */
    reset() {
        this.stop();
        this.remainingMinutes = this.initialMinutes;
        this.remainingSeconds = this.initialSeconds;
        this.update();
    }

    /**
     * Update the countdown display
     * @private
     */
    update() {
        // Format and display time
        const formattedTime = this.options.format(this.remainingMinutes, this.remainingSeconds);
        this.element.textContent = formattedTime;

        // Call onTick callback if provided
        if (this.options.onTick) {
            this.options.onTick(this.remainingMinutes, this.remainingSeconds);
        }

        // Decrease time
        if (this.remainingSeconds > 0) {
            this.remainingSeconds--;
        } else if (this.remainingMinutes > 0) {
            this.remainingMinutes--;
            this.remainingSeconds = 59;
        } else {
            // Time's up
            this.stop();
            if (this.options.onComplete) {
                this.options.onComplete();
            }
        }
    }

    /**
     * Cleanup - stop timer and clear references
     */
    cleanup() {
        this.stop();
        this.element = null;
    }

    /**
     * Get current remaining time
     * @returns {{minutes: number, seconds: number}}
     */
    getRemainingTime() {
        return {
            minutes: this.remainingMinutes,
            seconds: this.remainingSeconds
        };
    }

    /**
     * Static method to auto-initialize all countdown timers from data attributes
     * Finds elements with .countdown-timer class and data-minutes/data-seconds attributes
     * 
     * @param {HTMLElement|string} container - Container element or selector to search within (optional, defaults to document)
     */
    static autoInit(container = null) {
        const searchContainer = container ? 
            (typeof container === 'string' ? document.querySelector(container) : container) : 
            document;
        
        if (!searchContainer) return;

        const countdownElements = searchContainer.querySelectorAll('.countdown-timer:not([data-timer-initialized])');
        
        countdownElements.forEach((element) => {
            // Skip if already initialized
            if (element.dataset.timerInitialized === 'true') {
                return;
            }

            // Read from data attributes
            const minutes = parseInt(element.getAttribute('data-minutes')) || 0;
            const seconds = parseInt(element.getAttribute('data-seconds')) || 0;

            // Only initialize if there's time remaining
            if (minutes > 0 || seconds > 0) {
                // Parse format type from data attribute (optional)
                const formatType = element.getAttribute('data-format') || 'default';
                
                // Build options
                const options = {
                    format: CountdownTimer.getFormatFunction(formatType),
                    onComplete: () => {
                        // Handle completion callback from data attribute
                        const completeAction = element.getAttribute('data-on-complete');
                        if (completeAction === 'update-parent') {
                            // Special case: update parent element (for security panel)
                            const parentSpan = element.parentElement;
                            if (parentSpan && parentSpan.classList.contains('inline-flex')) {
                                parentSpan.className = 'inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-green-100 text-green-800';
                                parentSpan.innerHTML = 'Desbloqueado';
                            }
                        }
                    }
                };

                // Create and start timer
                const timer = new CountdownTimer(element, minutes, seconds, options);
                timer.start();

                // Mark as initialized
                element.dataset.timerInitialized = 'true';
                element.countdownTimerInstance = timer;
            }
        });
    }

    /**
     * Get format function based on format type
     * @param {string} formatType - Format type identifier
     * @returns {Function} Format function
     */
    static getFormatFunction(formatType) {
        switch (formatType) {
            case 'minutes-seconds':
                // Format as "Xm Ys"
                return (m, s) => {
                    if (m > 0 && s > 0) {
                        return `${m}m ${s}s`;
                    } else if (m > 0) {
                        return `${m}m`;
                    } else {
                        return `${s}s`;
                    }
                };
            case 'time':
                // Format as "M:SS"
                return (m, s) => {
                    return `${m}:${s.toString().padStart(2, '0')}`;
                };
            case 'default':
            default:
                // Default format: MM:SS
                return (m, s) => {
                    return m + ':' + String(s).padStart(2, '0');
                };
        }
    }
}

// Auto-initialize on DOM content loaded
if (typeof window !== 'undefined') {
    // Initialize on page load
    const initCountdownTimers = () => {
        CountdownTimer.autoInit();
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', () => {
            initCountdownTimers();
        });
    } else {
        initCountdownTimers();
    }

    // Listen for tab changes to initialize timers in newly visible tabs
    document.addEventListener('tabChanged', (e) => {
        const { targetId } = e.detail;
        const tabContent = document.getElementById(targetId);
        if (tabContent) {
            // Small delay to ensure tab is visible
            setTimeout(() => {
                CountdownTimer.autoInit(tabContent);
            }, 100);
        }
    });

    // Make available globally
    window.CountdownTimer = CountdownTimer;
}

