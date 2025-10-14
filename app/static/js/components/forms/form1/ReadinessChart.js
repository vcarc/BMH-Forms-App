// ReadinessChart Component
class ReadinessChart {
    constructor(containerId, score, config, isPrintMode = false) {
        this.containerId = containerId;
        this.score = parseFloat(score);
        this.config = config; // Backend configuration data
        this.animationTriggered = false; // Track if animation has been triggered
        this.isPrintMode = isPrintMode; // Whether we're in print mode (PDF generation)
        this.init();
    }

    init() {
        const container = document.getElementById(this.containerId);
        if (!container) {
            console.error('Container not found:', this.containerId);
            return;
        }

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
        for (let i = 0; i <= 14; i++) {
            scaleHTML += `<span class="scale-number">${i}</span>`;
        }
        return scaleHTML;
    }

    getStageColor() {
        // Use stages configuration to determine color based on score
        if (!this.config || !this.config.stages) {
            return 'rgb(239, 68, 68)'; // Default red
        }
        
        // Find the stage that contains this score
        for (const stage of this.config.stages) {
            const [minScore, maxScore] = stage.range;
            if (this.score >= minScore && this.score <= maxScore) {
                return stage.color;
            }
        }
        
        return 'rgb(239, 68, 68)'; // Default red
    }

    getColorForScore(score) {
        // Use stages configuration to determine color based on score
        if (!this.config || !this.config.stages) {
            return 'rgb(239, 68, 68)'; // Default red
        }
        
        // Find the stage that contains this score
        for (const stage of this.config.stages) {
            const [minScore, maxScore] = stage.range;
            if (score >= minScore && score <= maxScore) {
                return stage.color;
            }
        }
        
        return 'rgb(239, 68, 68)'; // Default red
    }

    calculateProgressWidth() {
        // Calculate position based on score using 0-14 scale
        // Bar should reach 100% at score 14, but visual scale goes to 15 for spacing
        const maxScore = 14; // Use 14 as max for bar positioning
        const percentage = Math.min(Math.max(this.score / maxScore, 0), 1);
        
        // Scale to 93.33% of container width (14/15) to end exactly at position 14
        // This leaves space for the 15 position without the bar extending past 14
        return percentage * (14/15) * 100;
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
        
        // Start with the color for score 0 (lowest score color)
        const initialColor = this.getColorForScore(0);
        progressBar.style.backgroundColor = initialColor;
        if (scoreDisplay) {
            scoreDisplay.style.color = initialColor;
        }
        
        // Animate the progress bar width (only transition width, not background-color)
        setTimeout(() => {
            progressBar.style.transition = 'width 1.5s ease-out';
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
                    
                    // Show badge with fade-in effect after animation completes
                    this.showBadgeWithFadeIn();
                }
                
                // Update score display with proper formatting
                scoreDisplay.textContent = Math.round(currentScore);
                
                // Update colors based on visual bar position, not animated score
                // Calculate current visual position of the bar
                const currentVisualPosition = (currentScore / 14) * 100; // Use 14 as max for visual alignment
                
                // Determine color based on visual position reaching segment boundaries
                let currentColor;
                if (currentVisualPosition >= (14 / 14) * 100) { // 100% - Green (Ação)
                    currentColor = 'rgb(34, 197, 94)';
                } else if (currentVisualPosition >= (11.01 / 14) * 100) { // 78.6% - Blue (Preparação)
                    currentColor = 'rgb(59, 130, 246)';
                } else if (currentVisualPosition >= (8.01 / 14) * 100) { // 57.2% - Orange (Contemplação)
                    currentColor = 'rgb(249, 115, 22)';
                } else { // Red (Pré-Contemplação)
                    currentColor = 'rgb(239, 68, 68)';
                }
                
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

        // Calculate position based on score using 0-14 scale
        // Bar should reach 100% at score 14, but visual scale goes to 15 for spacing
        const maxScore = 14; // Use 14 as max for bar positioning
        const percentage = Math.min(Math.max(this.score / maxScore, 0), 1);
        
        // Scale to 93.33% of container width (14/15) to end exactly at position 14
        // This leaves space for the 15 position without the bar extending past 14
        progressBar.style.width = `${percentage * (14/15) * 100}%`;
    }

    showBadgeWithFadeIn() {
        // Find the badge element in the score section
        const scoreSection = document.querySelector('.bg-gray-50.rounded-lg');
        if (scoreSection) {
            const badge = scoreSection.querySelector('span[class*="rounded-full"]');
            if (badge) {
                // Show badge with fade-in effect after a short delay
                setTimeout(() => {
                    badge.style.opacity = '1';
                    badge.style.transform = 'translateY(0)';
                }, 200);
            }
        }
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