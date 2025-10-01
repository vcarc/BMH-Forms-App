// RadarChart Component
class RadarChart {
    constructor(containerId, data) {
        this.containerId = containerId;
        this.data = data; // { precontemplation: X, contemplation: Y, action: Z, maintenance: W }
        console.log('RadarChart initialized with data:', this.data);
        this.init();
    }

    init() {
        const container = document.getElementById(this.containerId);
        if (!container) {
            console.error('Container not found:', this.containerId);
            return;
        }

        // Define base chart dimensions
        this.size = 400; // Base size for the chart
        this.center = this.size / 2;
        this.radius = 150; // Radius for the outer circle (scale 5)

        console.log('Container found, generating radar chart...');
        container.innerHTML = this.generateHTML();
        this.makeResponsive();
    }

    generateHTML() {
        const size = this.size;
        const center = this.center;
        const radius = this.radius;
        
        // Calculate positions for the 4 axes (90-degree intervals)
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

        return `
            <div class="radar-chart-container">
                <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" class="radar-chart-svg">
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
            </div>
        `;
    }

    calculateDataPoints(center, radius) {
        const dataOrder = ['precontemplation', 'contemplation', 'action', 'maintenance'];
        const angles = [-Math.PI / 2, 0, Math.PI / 2, Math.PI]; // Top, Right, Bottom, Left
        
        return dataOrder.map((key, index) => {
            const value = this.data[key] || 0;
            const normalizedValue = Math.max(0, Math.min(5, value)) / 5; // Clamp to 0-5 range
            const pointRadius = radius * normalizedValue;
            const angle = angles[index];
            
            return {
                x: center + pointRadius * Math.cos(angle),
                y: center + pointRadius * Math.sin(angle),
                value: value,
                label: this.getLabelForKey(key)
            };
        });
    }

    generateGridCircles(center, radius) {
        let circles = '';
        for (let i = 1; i <= 5; i++) {
            const circleRadius = (radius * i) / 5;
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
        return `<polygon points="${points}" class="data-polygon" />`;
    }

    generateDataPointsElements(dataPoints) {
        return dataPoints.map(point => 
            `<circle cx="${point.x}" cy="${point.y}" r="4" class="data-point" />`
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
            "Manutenção": 60        // Original x=-10, axis end x=50. Offset = 50-(-10)=60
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

            // Special handling for labels on mobile
            if (isMobile) {
                if (axis.angle === Math.PI && axis.label === "Manutenção") {
                    labelX = -22; // Fixed position for mobile
                } else if (axis.angle === 0 && axis.label === "Contemplação") {
                    labelX = 240; // Fixed position for mobile
                } else if (axis.angle === -Math.PI / 2 && axis.label === "Pré-Contemplação") {
                    labelY = 8; // Fixed position for mobile
                } else if (axis.angle === Math.PI / 2 && axis.label === "Ação") {
                    labelY = 210; // Fixed position for mobile
                }
            }

            // Adjust text anchor and dominant baseline based on angle to align text correctly
            if (axis.angle === -Math.PI / 2) { // Top - Pré-Contemplação
                textAnchor = "middle";
                dominantBaseline = "baseline"; // Aligns text baseline to the y-coordinate
            } else if (axis.angle === 0) { // Right - Contemplação
                textAnchor = "start"; // Text starts at the x-coordinate
                dominantBaseline = "middle";
            } else if (axis.angle === Math.PI / 2) { // Bottom - Ação
                textAnchor = "middle";
                dominantBaseline = "hanging"; // Aligns text top to the y-coordinate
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
        const labels = {
            'precontemplation': 'Pré-Contemplação',
            'contemplation': 'Contemplação',
            'action': 'Ação',
            'maintenance': 'Manutenção'
        };
        return labels[key] || key;
    }

    makeResponsive() {
        const container = document.querySelector('.radar-chart-container');
        if (!container) return;

        const resizeObserver = new ResizeObserver(() => {
            this.adjustSize();
        });
        
        resizeObserver.observe(container);
        this.adjustSize();
    }

    adjustSize() {
        const container = document.querySelector('.radar-chart-container');
        
        if (!container) return;

        const containerWidth = container.offsetWidth;
        const newSize = Math.min(containerWidth - 40, 400); // Account for padding, max 400px
        
        // Update chart dimensions
        this.size = newSize;
        this.center = newSize / 2;
        this.radius = (newSize * 150) / 400; // Scale radius proportionally
        
        // Regenerate the chart with new dimensions
        container.innerHTML = this.generateHTML();
    }
}

// Export for local use in form1 results
export default RadarChart;
