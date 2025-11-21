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
            console.warn('CountdownTimer: No element provided');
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
}

// Also make available globally for non-module usage
if (typeof window !== 'undefined') {
    window.CountdownTimer = CountdownTimer;
}

