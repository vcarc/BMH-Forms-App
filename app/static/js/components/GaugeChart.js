// Generic GaugeChart Component - Reusable across all forms
// Accepts rootElement (DOM node that contains #gauge-chart) or containerId (string) for backward compat
class GaugeChart {
    constructor(containerOrRoot, score, config, isPrintMode = false) {
        this.score = parseFloat(score);
        
        this._resolveRoot(containerOrRoot);
        
        // Handle both old config format and new backend config format
        if (config) {
            // New backend config format (snake_case)
            this.maxScore = config.max_score || config.maxScore || 100;
            this.levels = config.levels || [];
            this.currentLevel = config.current_level || null;
            this.allLevels = config.all_levels || config.levels || [];
            this.showLabels = config.show_labels || config.showLabels || false;
            this.showScoreLabel = config.show_score_label || config.showScoreLabel || false;
            this.showTable = config.show_table !== false && config.showTable !== false; // Check both naming conventions, default to true
            this.showDescriptionText = config.show_description_text !== false && config.showDescriptionText !== false; // Check both naming conventions, default to true
        } else {
            // Fallback values when no config is provided
            this.maxScore = 100;
            this.levels = [];
            this.currentLevel = null;
            this.allLevels = [];
            this.showLabels = false;
            this.showScoreLabel = false;
            this.showTable = true;
            this.showDescriptionText = true;
        }
        
        this.isPrintMode = isPrintMode;
        this.animationTriggered = false; // Track if animation has been triggered
        this.animationTimer = null; // Store timer reference for cleanup
        
        // Get backend data if available (legacy support) - scoped to root
        const dataScript = this.root ? (this.root.querySelector('[id^="gauge-chart-data-"]') || this.root.querySelector('#gauge-chart-data')) : document.getElementById('gauge-chart-data');
        
        if (dataScript && dataScript.textContent) {
            try {
                const backendData = JSON.parse(dataScript.textContent.trim());
                // Only override if not already set from config
                if (!this.currentLevel) this.currentLevel = backendData.current_level;
                if (!this.allLevels || this.allLevels.length === 0) this.allLevels = backendData.all_levels;
            } catch (e) {
                console.error('Error parsing backend data:', e);
            }
        }
        
        this.init();
    }

    _resolveRoot(containerOrRoot) {
        if (typeof containerOrRoot === 'string') {
            const el = document.getElementById(containerOrRoot);
            if (!el) {
                console.error('Container not found:', containerOrRoot);
                this.container = null;
                this.root = null;
                return;
            }
            this.container = el;
            this.root = el;
        } else {
            this.root = containerOrRoot;
            this.container = this.root.querySelector('[id^="gauge-chart-"]') || this.root.querySelector('[id^="depression-gauge-"]') || this.root.querySelector('[id^="anxiety-gauge-"]') || this.root.querySelector('[id^="stress-gauge-"]') || this.root.querySelector('#gauge-chart') || (this.root.id && /^(gauge-chart|depression-gauge|anxiety-gauge|stress-gauge)(-|$)/.test(this.root.id) ? this.root : null) || this.root;
        }
    }

    init() {
        if (!this.container) {
            return;
        }

        this.container.innerHTML = this.generateHTML();
        
        if (this.isPrintMode) {
            // In print mode (PDF generation), animate immediately
            this.animationTriggered = true;
            // Add a small delay to ensure DOM is fully rendered
            setTimeout(() => {
                this.animateGauge();
            }, 50);
        } else {
            // Normal web mode, use intersection observer
            this.setupIntersectionObserver();
        }
        
        // Note: SVG with viewBox handles scaling automatically, no need for resize handling
        // The viewBox="0 0 230 230" ensures the gauge scales properly on all screen sizes
    }

    generateHTML() {
        // Start with initial state (0 score, first level color) - animation will handle the progression
        const initialColor = this.getCurrentLevel().color;
        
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
                                  stroke-width="18"
                                  stroke-linecap="round"/>
                            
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
                            ${this.showScoreLabel ? `<div class="gauge-score-label">de ${this.maxScore}</div>` : ''}
                        </div>
                        
                        ${this.showLabels ? `
                        <!-- Gauge labels -->
                        <div class="gauge-label gauge-label-left">
                            <div class="gauge-label-text">Bom</div>
                        </div>
                        <div class="gauge-label gauge-label-right">
                            <div class="gauge-label-text">Ruim</div>
                        </div>
                        ` : ''}
                     </div>
                     
                     <!-- Current Result Description - always visible -->
                     <div class="current-result-description">
                         <div class="description-item current-result" style="border-color: ${this.getCurrentLevel().color};">
                             <div class="score-title-container">
                                 <div class="description-dot" style="background-color: ${this.getCurrentLevel().color};"></div>
                                 <div class="description-score-title">${this.getCurrentLevel().label}</div>
                             </div>
                             ${this.showDescriptionText ? `
                             <div class="description-text">
                                 ${this.getCurrentLevel().description}
                             </div>
                             ` : ''}
                         </div>
                     </div>
                     
                </div>
                
                ${this.showTable ? `
                <!-- Detailed descriptions -->
                <div class="gauge-descriptions">
                    <h4 class="gauge-descriptions-title">Tabela de Pontos</h4>
                    ${this.levels.map(level => `
                        <div class="description-item">
                            <div class="score-scale-title-container">
                                <div class="description-dot" style="background-color: ${level.color};"></div>
                                <div class="description-score-scale-title">${level.label}</div>
                            </div>
                            <div class="description-text">
                                ${level.description}
                            </div>
                        </div>
                    `).join('')}
                </div>
                ` : ''}
                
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

    getCurrentLevel() {
        // Find current level based on score using config levels
        for (const level of this.levels) {
            if (this.score >= level.range[0] && this.score <= level.range[1]) {
                return level;
            }
        }
        
        // Fallback to last level if score exceeds all ranges
        return this.levels[this.levels.length - 1];
    }

    setupIntersectionObserver() {
        if (!this.container) return;

        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    // Chart is now visible, trigger animation
                    this.animationTriggered = true;
                    this.animateGauge();
                    // Stop observing once animation is triggered
                    observer.unobserve(entry.target);
                }
            });
        }, {
            threshold: 0.3, // Trigger when 30% of the chart is visible
            rootMargin: '0px 0px -50px 0px' // Start animation slightly before fully visible
        });

        observer.observe(this.container);
    }

    animateGauge() {
        // Animate the progress arc - use scoped selectors
        const progressArc = this.container.querySelector('.gauge-progress-arc');
        const scoreValue = this.container.querySelector('.gauge-score-value');
        const scoreBadge = this.container.querySelector('#score-badge');
        
        if (progressArc && scoreValue) {
            // Clear any existing animation timer to prevent overlapping animations
            if (this.animationTimer) {
                clearInterval(this.animationTimer);
                this.animationTimer = null;
            }
            
            // Reset the stroke-dashoffset to full circumference (empty gauge)
            const radius = 92; // 15% larger than original 80
            const circumference = Math.PI * radius;
            progressArc.style.strokeDashoffset = circumference;
            
            // Start with current level color (correct color for the score)
            const initialColor = this.getCurrentLevel().color;
            progressArc.style.stroke = initialColor;
            scoreValue.style.color = initialColor;
            
            // Animate to the calculated offset
            setTimeout(() => {
                progressArc.style.transition = 'stroke-dashoffset 1.5s ease-in-out';
                progressArc.style.strokeDashoffset = this.calculateArcOffset();
            }, 100);

            // Animate the score value and color simultaneously
            let currentScore = 0;
            const increment = this.score / 60; // 60 frames for smooth animation
            const finalColor = this.getCurrentLevel().color;
            
            this.animationTimer = setInterval(() => {
                currentScore += increment;
                if (currentScore >= this.score) {
                    currentScore = this.score;
                    clearInterval(this.animationTimer);
                    this.animationTimer = null;
                }
                
                // Update score display
                scoreValue.textContent = Math.round(currentScore);
                
                // Use config levels for animation
                let currentColor;
                for (const level of this.levels) {
                    if (currentScore >= level.range[0] && currentScore <= level.range[1]) {
                        currentColor = level.color;
                        break;
                    }
                }
                // Fallback to last level if score exceeds all ranges
                if (!currentColor) {
                    currentColor = this.levels[this.levels.length - 1].color;
                }
                
                // Use the animated color
                progressArc.style.stroke = currentColor;
                scoreValue.style.color = currentColor;
                
                // Update score badge color if it exists
                if (scoreBadge) {
                    scoreBadge.style.backgroundColor = currentColor + '20';
                    scoreBadge.style.color = currentColor;
                }
            }, 25);
        }
    }

}

// Export for use across all forms
export default GaugeChart;
