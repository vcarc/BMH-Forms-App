/**
 * Client-side Time Service - Handles all frontend time operations
 */
class TimeService {
    constructor() {
        this.userTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
        this.init();
    }

    init() {
        // Send user timezone to server
        this.sendTimezoneToServer();
        // Initialize timestamp conversion
        this.convertTimestamps();
    }

    sendTimezoneToServer() {
        // Get timezone offset in minutes
        const now = new Date();
        const offsetMinutes = now.getTimezoneOffset();
        
        // Send timezone info to server
        fetch('/api/timezone', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': this.getCSRFToken(),
                'X-Timezone': this.userTimezone,
                'X-Timezone-Offset': (-offsetMinutes).toString() // Convert to UTC offset
            },
            body: JSON.stringify({
                timezone: this.userTimezone,
                offset: -offsetMinutes
            })
        }).catch(err => console.warn('Could not send timezone to server:', err));
    }

    getCurrentTime() {
        return new Date();
    }

    formatDateTime(date, format = 'datetime') {
        if (!date) return 'Data indisponível';
        
        const d = new Date(date);
        if (isNaN(d.getTime())) return 'Data inválida';

        const day = d.getDate().toString().padStart(2, '0');
        const month = (d.getMonth() + 1).toString().padStart(2, '0');
        const year = d.getFullYear();
        const shortYear = year.toString().slice(-2);
        const hours = d.getHours().toString().padStart(2, '0');
        const minutes = d.getMinutes().toString().padStart(2, '0');

        switch (format) {
            case 'date':
                return `${day}/${month}/${shortYear}`;
            case 'date-full':
                return `${day}/${month}/${year}`;
            case 'time':
                return `${hours}:${minutes}`;
            case 'datetime':
                return `${day}/${month}/${shortYear} às ${hours}:${minutes}`;
            case 'datetime-full':
                return `${day}/${month}/${year} ${hours}:${minutes}`;
            default:
                return `${day}/${month}/${shortYear} às ${hours}:${minutes}`;
        }
    }

    convertTimestamps() {
        // Find all elements with timestamp data (both old and new class names)
        const timestampElements = document.querySelectorAll('.timestamp-local, .formatted-time');
        
        timestampElements.forEach(element => {
            const utcTimestamp = element.getAttribute('data-utc');
            const format = element.getAttribute('data-format') || 'datetime';
            
            if (utcTimestamp) {
                try {
                    // Fix: Ensure the timestamp is treated as UTC
                    let utcDate;
                    if (utcTimestamp.includes('Z')) {
                        // Already has timezone info
                        utcDate = new Date(utcTimestamp);
                    } else if (utcTimestamp.includes('T')) {
                        // ISO format without timezone - treat as UTC
                        utcDate = new Date(utcTimestamp + 'Z');
                    } else {
                        // Fallback
                        utcDate = new Date(utcTimestamp);
                    }
                    
                    if (!isNaN(utcDate.getTime())) {
                        const localFormatted = this.formatDateTime(utcDate, format);
                        element.textContent = localFormatted;
                    } else {
                        element.textContent = 'Data indisponível';
                    }
                } catch (error) {
                    console.warn('Error converting timestamp:', error, 'UTC timestamp:', utcTimestamp);
                    element.textContent = 'Data indisponível';
                }
            }
        });
    }

    isFormExpired(createdAt, hours = 24) {
        const created = new Date(createdAt);
        const expiry = new Date(created.getTime() + (hours * 60 * 60 * 1000));
        return new Date() > expiry;
    }

    getTimeUntilExpiry(createdAt, hours = 24) {
        const created = new Date(createdAt);
        const expiry = new Date(created.getTime() + (hours * 60 * 60 * 1000));
        const now = new Date();
        
        if (now >= expiry) return 0;
        return expiry - now;
    }

    getCSRFToken() {
        return document.querySelector('meta[name=csrf-token]')?.getAttribute('content') || '';
    }
}

// Global instance
window.timeService = new TimeService();
