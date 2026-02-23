// RadarChart Component
// Accepts rootElement (DOM node that contains #radar-chart) or containerId (string) for backward compat
class RadarChart {
    constructor(containerOrRoot, data, config, isPrintMode = false) {
        this.data = data; // { precontemplation: X, contemplation: Y, action: Z, maintenance: W }
        this.config = config; // Backend configuration data
        this.isPrintMode = isPrintMode; // Whether we're in print mode (PDF generation)
        this.animationTriggered = false; // Track if animation has been triggered
        this._resolveRoot(containerOrRoot);
        if (!this.container) return;

        // Define base chart dimensions
        this.size = 400; // Base size for the chart
        this.center = this.size / 2;
        this.radius = 150; // Radius for the outer circle (scale 5)

        this.init();
    }

    _resolveRoot(containerOrRoot) {
        if (typeof containerOrRoot === 'string') {
            const el = document.getElementById(containerOrRoot);
            if (!el) {
                console.error('Container not found:', containerOrRoot);
                return;
            }
            this.container = el;
        } else {
            this.container = containerOrRoot.querySelector('[id^="radar-chart-"]') || containerOrRoot.querySelector('#radar-chart') || containerOrRoot;
        }
    }

    init() {
        this.container.innerHTML = this.generateHTML();
        
        if (this.isPrintMode) {
            // In print mode (PDF generation), animate immediately
            this.animationTriggered = true;
            this.animateRadarChart();
        } else {
            // Normal web mode, use intersection observer
            this.setupIntersectionObserver();
        }
        
        this.makeResponsive();
    }

    generateHTML() {
        const size = this.size;
        const center = this.center;
        const radius = this.radius;
        
        // Calculate positions for the 4 axes (90-degree intervals) - KEEP ORIGINAL POSITIONING
        const axes = [
            { label: 'Pré-Contemplação', angle: -Math.PI / 2, x: center, y: center - radius }, // Top
            { label: 'Contemplação', angle: 0, x: center + radius, y: center }, // Right
            { label: 'Ação', angle: Math.PI / 2, x: center, y: center + radius }, // Bottom
            { label: 'Manutenção', angle: Math.PI, x: center - radius, y: center } // Left
        ];

        // Calculate data points
        const dataPoints = this.calculateDataPoints(center, radius);

        // Generate concentric circles (grid lines)
        const gridCircles = this.generateGridCircles(center, radius);

        // Generate axes lines
        const axesLines = this.generateAxesLines(center, radius);

        // Generate data polygon
        const dataPolygon = this.generateDataPolygon(dataPoints);

        // Generate data points
        const dataPointsElements = this.generateDataPointsElements(dataPoints);

        // Generate labels
        const labels = this.generateLabels(axes);

        // Expand viewBox on mobile to accommodate labels positioned outside the chart
        const isMobile = size < 300;
        const viewBoxPadding = isMobile ? 20 : 0; // Extra padding for mobile labels
        const viewBoxSize = size + (viewBoxPadding * 2);
        const viewBoxOffset = -viewBoxPadding;
        
        return `
            <svg width="${size}" height="${size}" viewBox="${viewBoxOffset} ${viewBoxOffset} ${viewBoxSize} ${viewBoxSize}" class="radar-chart-svg">
                <!-- Grid circles -->
                ${gridCircles}
                
                <!-- Axes lines -->
                ${axesLines}
                
                <!-- Data polygon -->
                ${dataPolygon}
                
                <!-- Data points -->
                ${dataPointsElements}
                
                <!-- Labels -->
                ${labels}
            </svg>
        `;
    }

    calculateDataPoints(center, radius) {
        // Keep original hardcoded data order and angles for positioning (preserve exact appearance)
        const dataOrder = ['precontemplation', 'contemplation', 'action', 'maintenance'];
        const angles = [-Math.PI / 2, 0, Math.PI / 2, Math.PI]; // Top, Right, Bottom, Left
        const maxValue = this.config?.max_value || 5;
        
        return dataOrder.map((key, index) => {
            const value = this.data[key] || 0;
            const normalizedValue = Math.max(0, Math.min(maxValue, value)) / maxValue; // Clamp to 0-maxValue range
            const pointRadius = radius * normalizedValue;
            const angle = angles[index];
            
            // Pure renderer - use backend config for label
            const label = this.getLabelForKey(key);
            
            return {
                x: center + pointRadius * Math.cos(angle),
                y: center + pointRadius * Math.sin(angle),
                value: value,
                label: label
            };
        });
    }

    generateGridCircles(center, radius) {
        let circles = '';
        const maxValue = this.config?.max_value || 5;
        for (let i = 1; i <= maxValue; i++) {
            const circleRadius = (radius * i) / maxValue;
            circles += `<circle cx="${center}" cy="${center}" r="${circleRadius}" class="grid-circle" />`;
        }
        return circles;
    }

    generateAxesLines(center, radius) {
        const angles = [-Math.PI / 2, 0, Math.PI / 2, Math.PI]; // Top, Right, Bottom, Left
        let lines = '';
        
        angles.forEach(angle => {
            const endX = center + radius * Math.cos(angle);
            const endY = center + radius * Math.sin(angle);
            lines += `<line x1="${center}" y1="${center}" x2="${endX}" y2="${endY}" class="axis-line" />`;
        });
        
        return lines;
    }

    generateDataPolygon(dataPoints) {
        const points = dataPoints.map(point => `${point.x},${point.y}`).join(' ');
        const initialOpacity = this.isPrintMode ? '1' : '0';
        const initialTransform = this.isPrintMode ? 'scale(1)' : 'scale(0)';
        return `<polygon points="${points}" class="data-polygon" style="opacity: ${initialOpacity}; transform: ${initialTransform}; transform-origin: ${this.center}px ${this.center}px;" />`;
    }

    generateDataPointsElements(dataPoints) {
        const initialOpacity = this.isPrintMode ? '1' : '0';
        return dataPoints.map((point, index) => 
            `<circle cx="${point.x}" cy="${point.y}" r="4" class="data-point" style="opacity: ${initialOpacity};" data-delay="${index * 200}" />`
        ).join('');
    }

    generateLabels(axes) {
        const center = this.center;
        const radius = this.radius;
        
        // Check if we're on mobile (chart size < 300px)
        const isMobile = this.size < 300;

        // Define individual offsets from the outer radius for each label (based on original 400px chart)
        // These offsets are in the chart's internal coordinate system and will scale with the chart.
        const offsets = {
            "Pré-Contemplação": 30, // Original y=20, axis end y=50. Offset = 50-20=30
            "Contemplação": 70,     // Original x=420, axis end x=350. Offset = 420-350=70
            "Ação": 30,             // Original y=380, axis end y=350. Offset = 380-350=30
            "Manutenção": 65        // Updated to 65px distance
        };

        return axes.map(axis => {
            let labelX, labelY, textAnchor, dominantBaseline;
            const currentOffset = offsets[axis.label] || 0; // Get specific offset for the label

            // Calculate label distance from the center: radius + individual offset
            const labelDistance = radius + currentOffset;

            // Calculate base position using polar coordinates
            // The angle is already relative to the center (0 degrees is right, -90 degrees is top)
            labelX = center + Math.cos(axis.angle) * labelDistance;
            labelY = center + Math.sin(axis.angle) * labelDistance;

            // Special handling for labels on mobile - position outside container edges
            if (isMobile) {
                const sidePadding = 25; // 25px for left and right labels
                const topBottomPadding = 0; // 0px for top and bottom labels
                
                if (axis.angle === Math.PI && axis.label === "Manutenção") {
                    // Left label - 20px to the left of container edge
                    labelX = -20;
                } else if (axis.angle === 0 && axis.label === "Contemplação") {
                    // Right label - 25px to the right of container edge
                    labelX = this.size + 25;
                } else if (axis.angle === -Math.PI / 2 && axis.label === "Pré-Contemplação") {
                    // Top label - 15px outside the chart
                    labelY = center - radius - 15; // 15px outside the chart
                } else if (axis.angle === Math.PI / 2 && axis.label === "Ação") {
                    // Bottom label - 18px outside the chart
                    labelY = center + radius + 18; // 18px outside the chart
                }
            }

            // Adjust text anchor and dominant baseline based on angle to align text correctly
            if (axis.angle === -Math.PI / 2) { // Top - Pré-Contemplação
                textAnchor = "middle";
                if (isMobile) {
                    dominantBaseline = "hanging"; // On mobile, align text top to the y-coordinate
                } else {
                    dominantBaseline = "baseline"; // Aligns text baseline to the y-coordinate
                }
            } else if (axis.angle === 0) { // Right - Contemplação
                textAnchor = "start"; // Text starts at the x-coordinate
                dominantBaseline = "middle";
            } else if (axis.angle === Math.PI / 2) { // Bottom - Ação
                textAnchor = "middle";
                if (isMobile) {
                    dominantBaseline = "baseline"; // On mobile, align text baseline to the y-coordinate
                } else {
                    dominantBaseline = "hanging"; // Aligns text top to the y-coordinate
                }
            } else if (axis.angle === Math.PI) { // Left - Manutenção
                textAnchor = "end"; // Text ends at the x-coordinate
                dominantBaseline = "middle";
            } else {
                // Fallback for other angles, though not expected with 4 fixed axes
                textAnchor = "middle";
                dominantBaseline = "middle";
            }

            return `<text x="${labelX}" y="${labelY}" class="axis-label" text-anchor="${textAnchor}" dominant-baseline="${dominantBaseline}">${axis.label}</text>`;
        }).join('');
    }

    getLabelForKey(key) {
        // Pure renderer - use backend config for labels only
        if (!this.config || !this.config.subscales || !this.config.subscales[key]) {
            // No fallback - backend should always provide complete config
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn(`No backend config found for subscale: ${key}`);
            return key; // Return key as fallback
        }
        
        return this.config.subscales[key].label;
    }

    setupIntersectionObserver() {
        if (!this.container) return;

        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    // Chart is now visible, trigger animation
                    this.animationTriggered = true;
                    this.animateRadarChart();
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

    animateRadarChart() {
        // Animate the data polygon (scoped to container)
        const dataPolygon = this.container.querySelector('.data-polygon');
        if (dataPolygon) {
            setTimeout(() => {
                dataPolygon.style.transition = 'opacity 0.8s ease-out, transform 1.2s ease-out';
                dataPolygon.style.opacity = '1';
                dataPolygon.style.transform = 'scale(1)';
            }, 200);
        }

        // Animate the data points with staggered timing (fade in only)
        // Wait for polygon animation to complete (200ms delay + 1200ms duration = 1400ms total)
        const dataPoints = this.container.querySelectorAll('.data-point');
        dataPoints.forEach((point, index) => {
            const delay = parseInt(point.dataset.delay) || (index * 200);
            setTimeout(() => {
                point.style.transition = 'opacity 0.6s ease-out';
                point.style.opacity = '1';
            }, 1400 + delay); // Start after polygon animation is completely done
        });
    }

    makeResponsive() {
        // this.container is the div.radar-chart-container
        if (!this.container) return;

        const resizeObserver = new ResizeObserver(() => {
            this.adjustSize();
            // Re-trigger animation if it was already triggered
            if (this.animationTriggered) {
                this.animateRadarChart();
            }
        });
        
        resizeObserver.observe(this.container);
        this.adjustSize();
    }

    adjustSize() {
        if (!this.container) return;
        
        const container = this.container;

        const containerWidth = container.offsetWidth;
        const newSize = Math.min(containerWidth - 40, 400); // Account for padding, max 400px
        
        // Update chart dimensions
        this.size = newSize;
        this.center = newSize / 2;
        this.radius = (newSize * 150) / 400; // Scale radius proportionally
        
        // Regenerate the chart with new dimensions
        this.container.innerHTML = this.generateHTML();
    }
}

// Export for local use in form1 results
export default RadarChart;
