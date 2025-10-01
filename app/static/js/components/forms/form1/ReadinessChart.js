// ReadinessChart Component
class ReadinessChart {
    constructor(containerId, score) {
        this.containerId = containerId;
        this.score = parseFloat(score);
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
        this.positionProgressBar();
        this.makeResponsive();
    }

    generateHTML() {
        const stageColor = this.getStageColor();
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
                        <div class="progress-bar" id="progress-bar" style="background-color: ${stageColor};">
                            <span class="progress-value">${this.score.toFixed(2)}</span>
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
        
        // Position the value text at the right end of the progress bar
        const valueText = progressBar.querySelector('.progress-value');
        if (valueText) {
            // Position text at the right end of the progress bar
            valueText.style.left = 'auto';
            valueText.style.right = '8px';
            valueText.style.marginLeft = '0';
        }
    }

    makeResponsive() {
        // Add responsive behavior
        const container = document.querySelector('.readiness-chart-container');
        if (!container) return;

        const resizeObserver = new ResizeObserver(() => {
            this.positionProgressBar();
        });
        
        resizeObserver.observe(container);
    }
}

// Export for local use in form1 results
export default ReadinessChart; 