// GaugeChart Component for Form2 (Roda da Saúde)
class GaugeChart {
    constructor(containerId, score) {
        this.containerId = containerId;
        this.score = parseFloat(score);
        this.maxScore = 90; // 18 questions * 5 points max
        this.init();
    }

    init() {
        const container = document.getElementById(this.containerId);
        if (!container) {
            return;
        }

        container.innerHTML = this.generateHTML();
        
        // Add a small delay to ensure DOM is fully rendered
        setTimeout(() => {
            this.animateGauge();
            this.makeResponsive();
        }, 50);
    }

    generateHTML() {
        // Start with initial state (0 score, red color) - animation will handle the progression
        const initialColor = '#ef4444'; // Red - starting color
        
        return `
            <div class="gauge-chart-container">
                <!-- Main gauge container -->
                <div class="gauge-chart-main">
                    <!-- Gauge background circle -->
                    <div class="gauge-background">
                        <svg class="gauge-svg" viewBox="0 0 230 230">
                            <!-- Background arc (semicircle from top) -->
                            <path class="gauge-bg-arc" 
                                  d="M 23 115 A 92 92 0 0 1 207 115" 
                                  fill="none" 
                                  stroke="#e5e7eb" 
                                  stroke-width="18"/>
                            
                            <!-- Progress arc (semicircle from top) - starts empty -->
                            <path class="gauge-progress-arc" 
                                  d="M 23 115 A 92 92 0 0 1 207 115" 
                                  fill="none" 
                                  stroke="${initialColor}" 
                                  stroke-width="18"
                                  stroke-linecap="round"
                                  stroke-dasharray="${this.calculateArcLength()}"
                                  stroke-dashoffset="${this.calculateArcLength()}"/>
                        </svg>
                        
                        <!-- Score display - starts at 0 -->
                        <div class="gauge-score-display">
                            <div class="gauge-score-value" style="color: ${initialColor};">0</div>
                            <div class="gauge-score-label">de ${this.maxScore}</div>
                        </div>
                     </div>
                     
                     <!-- Current Result Description - always visible -->
                     <div class="current-result-description">
                         <div class="description-item current-result" style="border-color: ${this.getLevelColor(this.getHealthLevel())};">
                             <div class="description-dot" style="background-color: ${this.getLevelColor(this.getHealthLevel())};"></div>
                             <div class="description-text">
                                 <strong>${this.getScoreRange()}:</strong> ${this.getCurrentResultDescription()}
                             </div>
                         </div>
                     </div>
                     
                </div>
                
                <!-- Detailed descriptions -->
                <div class="gauge-descriptions">
                    <div class="description-item">
                        <div class="description-dot" style="background-color: #ef4444;"></div>
                        <div class="description-text">
                            <strong>18-32:</strong> Você necessita de ajuda profissional imediata para reduzir o risco de doenças e ajudar a desenvolver hábitos saudáveis.
                        </div>
                    </div>
                    <div class="description-item">
                        <div class="description-dot" style="background-color: #f59e0b;"></div>
                        <div class="description-text">
                            <strong>33-47:</strong> É a hora de buscar suporte para ajudar a desenvolver hábitos saudáveis.
                        </div>
                    </div>
                    <div class="description-item">
                        <div class="description-dot" style="background-color: #eab308;"></div>
                        <div class="description-text">
                            <strong>48-62:</strong> Nada mal, mas, o suporte poderia ajudá-lo a viver em seu potencial máximo.
                        </div>
                    </div>
                    <div class="description-item">
                        <div class="description-dot" style="background-color: #3b82f6;"></div>
                        <div class="description-text">
                            <strong>63-76:</strong> Você está chegando lá, continue com o bom trabalho!
                        </div>
                    </div>
                    <div class="description-item">
                        <div class="description-dot" style="background-color: #10b981;"></div>
                        <div class="description-text">
                            <strong>77-90:</strong> Você está indo muito bem! No caminho certo para a saúde e bem-estar ótimos!
                        </div>
                    </div>
                </div>
                
            </div>
        `;
    }

    calculateArcLength() {
        // Calculate the circumference of the arc (semicircle)
        const radius = 92; // 15% larger than original 80
        const circumference = Math.PI * radius;
        return circumference;
    }

    calculateArcOffset() {
        // Calculate the offset to show the progress
        const radius = 92; // 15% larger than original 80
        const circumference = Math.PI * radius;
        const percentage = this.score / this.maxScore;
        return circumference - (circumference * percentage);
    }

    getHealthLevel() {
        if (this.score <= 32) {
            return 'Necessita Ajuda';
        } else if (this.score <= 47) {
            return 'Buscar Suporte';
        } else if (this.score <= 62) {
            return 'Nada Mal';
        } else if (this.score <= 76) {
            return 'Chegando Lá';
        } else {
            return 'Muito Bem';
        }
    }

    getLevelColor(level) {
        switch (level) {
            case 'Necessita Ajuda':
                return '#ef4444'; // Red
            case 'Buscar Suporte':
                return '#f59e0b'; // Orange
            case 'Nada Mal':
                return '#eab308'; // Yellow
            case 'Chegando Lá':
                return '#3b82f6'; // Blue
            case 'Muito Bem':
                return '#10b981'; // Green
            default:
                return '#6b7280'; // Gray
        }
    }

    getColorForScore(score) {
        // Get color based on any score value (for animation)
        if (score <= 32) {
            return '#ef4444'; // Red
        } else if (score <= 47) {
            return '#f59e0b'; // Orange
        } else if (score <= 62) {
            return '#eab308'; // Yellow
        } else if (score <= 76) {
            return '#3b82f6'; // Blue
        } else {
            return '#10b981'; // Green
        }
    }

    getScoreRange() {
        if (this.score <= 32) {
            return '18-32';
        } else if (this.score <= 47) {
            return '33-47';
        } else if (this.score <= 62) {
            return '48-62';
        } else if (this.score <= 76) {
            return '63-76';
        } else {
            return '77-90';
        }
    }

    getCurrentResultDescription() {
        if (this.score <= 32) {
            return 'Você necessita de ajuda profissional imediata para reduzir o risco de doenças e ajudar a desenvolver hábitos saudáveis.';
        } else if (this.score <= 47) {
            return 'É a hora de buscar suporte para ajudar a desenvolver hábitos saudáveis.';
        } else if (this.score <= 62) {
            return 'Nada mal, mas, o suporte poderia ajudá-lo a viver em seu potencial máximo.';
        } else if (this.score <= 76) {
            return 'Você está chegando lá, continue com o bom trabalho!';
        } else {
            return 'Você está indo muito bem! No caminho certo para a saúde e bem-estar ótimos!';
        }
    }

    animateGauge() {
        // Animate the progress arc
        const progressArc = document.querySelector('.gauge-progress-arc');
        const scoreValue = document.querySelector('.gauge-score-value');
        
        if (progressArc && scoreValue) {
            // Reset the stroke-dashoffset to full circumference (empty gauge)
            const radius = 92; // 15% larger than original 80
            const circumference = Math.PI * radius;
            progressArc.style.strokeDashoffset = circumference;
            
            // Start with red color (lowest score color)
            progressArc.style.stroke = '#ef4444';
            scoreValue.style.color = '#ef4444';
            
            // Animate to the calculated offset
            setTimeout(() => {
                progressArc.style.transition = 'stroke-dashoffset 1.5s ease-in-out';
                progressArc.style.strokeDashoffset = this.calculateArcOffset();
            }, 100);

            // Animate the score value and color simultaneously
            let currentScore = 0;
            const increment = this.score / 60; // 60 frames for smooth animation
            const timer = setInterval(() => {
                currentScore += increment;
                if (currentScore >= this.score) {
                    currentScore = this.score;
                    clearInterval(timer);
                }
                
                // Update score display
                scoreValue.textContent = Math.round(currentScore);
                
                // Update colors based on current animated score
                const currentColor = this.getColorForScore(currentScore);
                progressArc.style.stroke = currentColor;
                scoreValue.style.color = currentColor;
            }, 25);
        }
    }

    makeResponsive() {
        // Add responsive behavior
        const container = document.querySelector('.gauge-chart-container');
        if (!container) return;

        const resizeObserver = new ResizeObserver(() => {
            // Recalculate positions if needed
            this.animateGauge();
        });
        
        resizeObserver.observe(container);
    }
}

// Export for local use in form2 results
export default GaugeChart;