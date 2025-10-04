// ReadinessChart Component
class ReadinessChart {
    constructor(containerId, score, isPrintMode = false) {
        this.containerId = containerId;
        this.score = parseFloat(score);
        this.animationTriggered = false; // Track if animation has been triggered
        this.isPrintMode = isPrintMode; // Whether we're in print mode (PDF generation)
        console.log('ReadinessChart initialized with score:', this.score);
        this.init();
    }

    init() {
        const container = document.getElementById(this.containerId);
        if (!container) {
            console.error('Container not found:', this.containerId);
            return;
        }

        console.log('Container found, generating HTML...');
        container.innerHTML = this.generateHTML();
        
        // Always animate immediately since this chart is visible on page load
        this.animationTriggered = true;
        this.animateProgressBar();
        
        this.makeResponsive();
    }

    generateHTML() {
        const stageColor = this.getStageColor();
        const initialWidth = this.isPrintMode ? this.calculateProgressWidth() : 0;
        
        // Set initial score display value
        if (!this.isPrintMode) {
            const scoreDisplay = document.getElementById('readiness-score-display');
            if (scoreDisplay) {
                scoreDisplay.textContent = '0';
            }
        }
        
        return `
            <div class="readiness-chart-container">
                <!-- Main chart container -->
                <div class="readiness-chart-main">
                    <!-- Section labels -->
                    <div class="readiness-sections">
                        <div class="readiness-section precontemplation">
                            <span class="section-label">Pré-Contemplação</span>
                        </div>
                        <div class="readiness-section contemplation">
                            <span class="section-label">Contemplação</span>
                        </div>
                        <div class="readiness-section preparation">
                            <span class="section-label">Preparação</span>
                        </div>
                        <div class="readiness-section action">
                            <span class="section-label">Ação</span>
                        </div>
                    </div>
                    
                    <!-- Progress bar container -->
                    <div class="progress-container">
                        <div class="progress-bar" id="progress-bar" 
                             style="background-color: ${stageColor}; width: ${initialWidth}%; transition: none;">
                        </div>
                    </div>
                </div>
                
                <!-- Numerical scale -->
                <div class="numerical-scale">
                    ${this.generateScale()}
                </div>
            </div>
        `;
    }

    generateScale() {
        let scaleHTML = '';
        for (let i = 0; i <= 15; i++) {
            scaleHTML += `<span class="scale-number">${i}</span>`;
        }
        return scaleHTML;
    }

    getStageColor() {
        // Determine stage based on readiness score (same logic as Python backend)
        if (this.score <= 8) {
            return 'rgb(239, 68, 68)'; // Red for Pré-Contemplação
        } else if (this.score <= 11) {
            return 'rgb(249, 115, 22)'; // Orange for Contemplação
        } else if (this.score <= 14) {
            return 'rgb(59, 130, 246)'; // Blue for Preparação
        } else {
            return 'rgb(34, 197, 94)'; // Green for Ação
        }
    }

    getColorForScore(score) {
        // Get color based on any score value (for animation)
        if (score <= 8) {
            return 'rgb(239, 68, 68)'; // Red for Pré-Contemplação
        } else if (score <= 11) {
            return 'rgb(249, 115, 22)'; // Orange for Contemplação
        } else if (score <= 14) {
            return 'rgb(59, 130, 246)'; // Blue for Preparação
        } else {
            return 'rgb(34, 197, 94)'; // Green for Ação
        }
    }

    calculateProgressWidth() {
        // Calculate position based on score (0-15 scale)
        const maxScore = 15;
        const percentage = Math.min(Math.max(this.score / maxScore, 0), 1);
        
        // Set width for horizontal progress bar across vertical sections
        // Add some margin to prevent going outside container
        const adjustedPercentage = Math.min(percentage * 0.95, 0.95);
        return adjustedPercentage * 100;
    }


    animateProgressBar() {
        const progressBar = document.getElementById('progress-bar');
        const scoreDisplay = document.getElementById('readiness-score-display');
        
        if (!progressBar) {
            console.error('Progress bar not found');
            return;
        }

        // Calculate target width
        const targetWidth = this.calculateProgressWidth();
        
        // Start with red color (lowest score color)
        progressBar.style.backgroundColor = 'rgb(239, 68, 68)'; // Red
        if (scoreDisplay) {
            scoreDisplay.style.color = 'rgb(239, 68, 68)'; // Red
        }
        
        // Animate the progress bar width
        setTimeout(() => {
            progressBar.style.transition = 'width 1.5s ease-out, background-color 1.5s ease-out';
            progressBar.style.width = `${targetWidth}%`;
        }, 100);

        // Animate the score display counting up and color changes
        if (scoreDisplay) {
            let currentScore = 0;
            const increment = this.score / 60; // 60 frames for smooth animation
            const timer = setInterval(() => {
                currentScore += increment;
                if (currentScore >= this.score) {
                    currentScore = this.score;
                    clearInterval(timer);
                }
                
                // Update score display with proper formatting
                scoreDisplay.textContent = Math.round(currentScore);
                
                // Update colors based on current animated score
                const currentColor = this.getColorForScore(currentScore);
                progressBar.style.backgroundColor = currentColor;
                scoreDisplay.style.color = currentColor;
            }, 25);
        }
    }

    positionProgressBar() {
        const progressBar = document.getElementById('progress-bar');
        if (!progressBar) {
            console.error('Progress bar not found');
            return;
        }

        // Calculate position based on score (0-15 scale)
        const maxScore = 15;
        const percentage = Math.min(Math.max(this.score / maxScore, 0), 1);
        
        console.log('Positioning progress bar:', this.score, 'percentage:', percentage);
        
        // Set width for horizontal progress bar across vertical sections
        // Add some margin to prevent going outside container
        const adjustedPercentage = Math.min(percentage * 0.95, 0.95);
        progressBar.style.width = `${adjustedPercentage * 100}%`;
    }

    makeResponsive() {
        // Add responsive behavior
        const container = document.querySelector('.readiness-chart-container');
        if (!container) return;

        const resizeObserver = new ResizeObserver(() => {
            // Only recalculate if animation has already been triggered
            if (this.animationTriggered) {
                // Small delay to ensure CSS transitions complete
                setTimeout(() => {
                    this.animateProgressBar();
                }, 100);
            }
        });
        
        resizeObserver.observe(container);
        
        // Also listen for orientation changes on mobile
        window.addEventListener('orientationchange', () => {
            if (this.animationTriggered) {
                setTimeout(() => {
                    this.animateProgressBar();
                }, 300); // Longer delay for orientation change
            }
        });
    }
}

// Export for local use in form1 results
export default ReadinessChart; 