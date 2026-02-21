/**
 * CompareView Component - Orchestrates comparison view functionality
 *
 * Handles:
 * - Scroll sync between form containers (desktop)
 */

class CompareView {
    constructor() {
        this.init();
    }

    init() {
        this.setupScrollSync();
    }

    setupScrollSync() {
        if (window.innerWidth < 768) return;
        const containers = document.querySelectorAll('.compare-form-container');
        if (containers.length <= 1) return;
        containers.forEach(container => {
            container.addEventListener('scroll', (e) => {
                const scrollTop = e.target.scrollTop;
                containers.forEach(other => {
                    if (other !== e.target) other.scrollTop = scrollTop;
                });
            });
        });
    }
}

document.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('comparison-grid')) {
        new CompareView();
    }
});

export default CompareView;
