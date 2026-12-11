// Progress Tracking Module
export class ProgressTracker {
    // The question view is swapped in after the page loads (the introduction has no progress bar), so the elements and
    // values are read from the page each time progress is drawn rather than once at start-up.
    updateProgress() {
        const total = parseInt(document.getElementById('total-questions')?.value, 10);
        const current = parseInt(document.getElementById('current-question')?.value, 10);
        if (!total || !current) {
            return; // Not on a question
        }
        const isLast = document.getElementById('is-last-question')?.value === 'true';
        const percentage = isLast ? 99 : (current - 1) / total * 100;

        const bar = document.getElementById('progress-bar');
        if (bar) {
            bar.style.width = `${percentage}%`;
        }
        const label = document.getElementById('progress-percentage');
        if (label) {
            label.textContent = `${Math.round(percentage)}%`;
        }
    }
}
