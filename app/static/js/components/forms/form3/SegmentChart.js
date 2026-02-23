/**
 * SegmentChart.js - Form3 Segment Analysis Chart
 * Displays metabolic tracking segments with scores, where higher scores create larger segments
 */

export default class SegmentChart {
    constructor(containerIdOrElement, segmentData, config, isPrintMode = false) {
        
        this.segmentData = segmentData;
        this.config = config;
        this.isPrintMode = isPrintMode;
        this.animationTriggered = false;
        // Support both id string (result view) and element (compare view: form container)
        if (typeof containerIdOrElement === 'string') {
            this.container = document.getElementById(containerIdOrElement);
            this.containerId = containerIdOrElement;
        } else if (containerIdOrElement && containerIdOrElement.nodeType === 1) {
            const el = containerIdOrElement;
            // Compare view: pass column container; find chart inside it (id = segment-chart-{short_id}). Single result: id string passed.
            this.container = el.querySelector('[id^="segment-chart-"]') || el.querySelector('#segment-chart') || (el.id && el.id.startsWith('segment-chart') ? el : null) || el;
            this.containerId = this.container.id || 'segment-chart';
        } else {
            this.container = null;
            this.containerId = null;
        }
        
        if (!this.container) {
            console.error('SegmentChart: container not found', containerIdOrElement);
            return;
        }
        
        this.init();
    }
    
    /**
     * Returns 'stacked' for mobile/compare (narrow), 'puzzle' for desktop/iPad
     */
    getLayoutMode() {
        if (!this.container) return 'puzzle';
        const viewportW = typeof window !== 'undefined' ? window.innerWidth : 800;
        const rect = this.container.getBoundingClientRect && this.container.getBoundingClientRect();
        const containerW = rect && rect.width > 0 ? rect.width : viewportW;
        const isMobile = viewportW <= 768;
        const isSmallMobile = viewportW <= 480;
        const isNarrow = containerW <= 599; // compare view or narrow card
        return (isMobile || isSmallMobile || isNarrow) ? 'stacked' : 'puzzle';
    }
    
    init() {
        
        this.setupContainer();
        this.calculateSegmentSizes();
        this.renderChart();
        this.addEventListeners();
        this.setupIntersectionObserver();
    }
    
    setupContainer() {
        // Clear any existing content
        this.container.innerHTML = '';
        
        // Set container styles - auto height to fit all content
        this.container.style.position = 'relative';
        this.container.style.width = '100%';
        this.container.style.height = 'auto';
        this.container.style.minHeight = this.isPrintMode ? '400px' : '500px';
        this.container.style.overflow = 'visible';
    }
    
    calculateSegmentSizes() {
        
        // Check if segmentData is empty or invalid
        if (!this.segmentData || Object.keys(this.segmentData).length === 0) {
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('No segment data available');
            this.segments = [];
            return;
        }
        
        // Sort segments by score (highest first)
        const sortedSegments = Object.entries(this.segmentData)
            .map(([name, data]) => {
                return {
                    name: this.formatSegmentName(name),
                    rawScore: data.raw_score || 0,
                    percentage: data.percentage || 0,
                    originalName: name
                };
            })
            .sort((a, b) => b.rawScore - a.rawScore);
            
        
        // Calculate total score for proportional sizing
        const totalScore = sortedSegments.reduce((sum, segment) => sum + segment.rawScore, 0);
        
        // Calculate segment sizes and positions
        this.segments = sortedSegments.map((segment, index) => {
            // Use raw score for size calculation, but ensure minimum visibility
            const maxScore = Math.max(...sortedSegments.map(s => s.rawScore));
            const sizeRatio = maxScore > 0 ? segment.rawScore / maxScore : 0;
            const baseSize = 100; // Base size for smallest segment
            const maxSize = 250; // Maximum size for largest segment
            const size = segment.rawScore > 0 ? baseSize + (sizeRatio * (maxSize - baseSize)) : baseSize;
            
            // Use the actual category color from form3, not sensitivity-based colors
            const color = this.getCategoryColor(segment.originalName);
            const tag = this.getSegmentTag(segment.rawScore);
            
            return {
                ...segment,
                size: Math.max(size, baseSize),
                color: color,
                tag: tag,
                index: index
            };
        });
    }
    
    formatSegmentName(name) {
        const nameMap = {
            'cabeça': 'Cabeça',
            'olhos': 'Olhos',
            'ouvidos': 'Ouvidos',
            'nariz': 'Nariz',
            'boca_garganta': 'Boca / Garganta',
            'pele': 'Pele',
            'coração': 'Coração',
            'pulmões': 'Pulmões',
            'trato_digestivo': 'Trato Digestivo',
            'articulações_músculos': 'Articulações / Músculos',
            'energia_atividade': 'Energia / Atividade',
            'mente': 'Mente',
            'emoções': 'Emoções',
            'outros': 'Outros'
        };
        return nameMap[name] || name;
    }
    
    getCategoryColor(segmentName) {
        // Map segment names to pastel category colors from form3
        const colorMap = {
            'cabeça': 'rgb(120, 150, 160)',           // Brighter blue grey
            'olhos': 'rgb(95, 160, 200)',            // Brighter blue
            'ouvidos': 'rgb(220, 130, 45)',          // Brighter orange
            'nariz': 'rgb(180, 120, 220)',            // Brighter purple
            'boca_garganta': 'rgb(200, 140, 160)',    // Brighter pink
            'pele': 'rgb(190, 140, 120)',             // Brighter beige
            'coração': 'rgb(200, 45, 45)',          // Brighter red
            'pulmões': 'rgb(105, 180, 180)',          // Brighter teal
            'trato_digestivo': 'rgb(125, 170, 100)',  // Brighter green
            'articulações_músculos': 'rgb(150, 105, 230)', // Brighter purple
            'energia_atividade': 'rgb(220, 175, 45)', // Brighter yellow
            'mente': 'rgb(105, 155, 210)',            // Brighter blue
            'emoções': 'rgb(205, 105, 150)',          // Brighter pink
            'outros': 'rgb(175, 155, 135)'            // Brighter brown
        };
        return colorMap[segmentName] || 'rgb(180, 180, 180)';
    }
    
    getSegmentTag(rawScore) {
        if (rawScore >= 10) return 'Alta Relevância';
        if (rawScore >= 7) return 'Relevância Moderada';
        if (rawScore >= 4) return 'Atenção Necessária';
        return 'Baixa Relevância';
    }
    
    renderChart() {
        
        // Check if we have segments to render
        if (!this.segments || this.segments.length === 0) {
            const noDataMessage = document.createElement('div');
            noDataMessage.innerHTML = `
                <div style="text-align: center; color: #666; font-style: italic; padding: 40px;">
                    Nenhum dado de segmento disponível
                </div>
                <div style="text-align: left; color: #999; font-size: 12px; padding: 20px; background: #f9f9f9; border-radius: 8px; margin: 20px;">
                    <strong>Debug - Raw segment data:</strong><br>
                    <pre style="white-space: pre-wrap; word-break: break-all;">${JSON.stringify(this.segmentData, null, 2)}</pre>
                </div>
            `;
            this.container.appendChild(noDataMessage);
            return;
        }
        
        const layoutMode = this.getLayoutMode();
        if (layoutMode === 'stacked') {
            this.renderStackedChart();
        } else {
            this.renderSVGChart();
        }
    }
    
    /**
     * Stacked layout: vertical list of segment cards (mobile and compare view).
     * Height is proportional to points: smallest score = 65px, highest scales up to keep proportion.
     */
    renderStackedChart() {
        const chartContainer = document.createElement('div');
        chartContainer.className = 'segment-chart-container segment-chart-stacked';

        const MIN_SEGMENT_HEIGHT_PX = 65;
        const HEIGHT_RANGE_PX = 100; // extra height from min to max (max segment = 65 + 100 = 165px)

        const scores = this.segments.map(s => s.rawScore);
        const minScore = Math.min(...scores);
        const maxScore = Math.max(...scores);
        const scoreSpan = maxScore - minScore;

        this.segments.forEach((segment, index) => {
            const flipCard = document.createElement('div');
            flipCard.className = 'segment-flip-card segment-stacked-card';
            flipCard.setAttribute('data-segment-index', index);
            flipCard.setAttribute('data-segment-name', segment.originalName);

            const heightPx = scoreSpan > 0
                ? MIN_SEGMENT_HEIGHT_PX + ((segment.rawScore - minScore) / scoreSpan) * HEIGHT_RANGE_PX
                : MIN_SEGMENT_HEIGHT_PX;
            flipCard.style.height = `${Math.round(heightPx)}px`;
            flipCard.style.minHeight = `${MIN_SEGMENT_HEIGHT_PX}px`;

            const flipCardInner = document.createElement('div');
            flipCardInner.className = 'segment-flip-card-inner';

            const frontFace = document.createElement('div');
            frontFace.className = 'segment-flip-card-front';
            frontFace.style.background = segment.color;
            frontFace.style.color = 'rgba(255, 255, 255, 0.9)';
            if (segment.name.includes(' / ') && segment.name.length > 12) {
                const parts = segment.name.split(' / ');
                frontFace.innerHTML = `<span>${parts[0]} / ${parts[1]}</span>`;
            } else {
                frontFace.textContent = segment.name;
            }

            const backFace = document.createElement('div');
            backFace.className = 'segment-flip-card-back';
            backFace.style.background = segment.color;
            backFace.style.color = 'rgba(255, 255, 255, 0.9)';
            backFace.innerHTML = `
                <div class="segment-score">${segment.rawScore} pontos</div>
                <div class="segment-percentage">${segment.percentage}%</div>
                <div class="segment-tag" style="color: ${segment.color};">${segment.tag}</div>
            `;

            flipCardInner.appendChild(frontFace);
            flipCardInner.appendChild(backFace);
            flipCard.appendChild(flipCardInner);

            flipCard.addEventListener('click', (e) => {
                e.stopPropagation();
                this.handleSegmentClick(segment, flipCard);
            });

            if (!this.isPrintMode) {
                flipCard.style.opacity = '0';
            }

            chartContainer.appendChild(flipCard);
        });

        this.container.appendChild(chartContainer);
    }
    
    renderSVGChart() {
        
        // Create main chart container (puzzle/treemap for desktop and iPad)
        const chartContainer = document.createElement('div');
        chartContainer.className = 'segment-chart-container segment-chart-puzzle';
        chartContainer.style.cssText = `
            position: relative;
            width: 100%;
            height: 100%;
            padding: 20px;
            background: #f8fafc;
            border-radius: 12px;
        `;
        
        // Calculate total score for proportional sizing
        const totalScore = this.segments.reduce((sum, seg) => sum + seg.rawScore, 0);
        
        const viewportW = typeof window !== 'undefined' ? window.innerWidth : 800;
        const isMobile = viewportW <= 768;
        const isSmallMobile = viewportW <= 480;
        
        let viewBoxWidth, viewBoxHeight;
        if (isSmallMobile) {
            viewBoxWidth = Math.min(viewportW - 40, 400);
            viewBoxHeight = Math.max(800, (typeof window !== 'undefined' ? window.innerHeight : 600) * 0.8);
        } else if (isMobile) {
            viewBoxWidth = Math.min(viewportW - 40, 600);
            viewBoxHeight = Math.max(700, (typeof window !== 'undefined' ? window.innerHeight : 600) * 0.7);
        } else {
            viewBoxWidth = 800;
            viewBoxHeight = 600;
        }
        
        // Calculate treemap layout using viewBox dimensions
        const layoutResult = this.calculateTreemapLayout(this.segments, totalScore, viewBoxWidth, viewBoxHeight);
        const { rectangles, actualHeight } = layoutResult;
        
        // Validate rectangles fit within bounds
        this.validateAndFixRectangles(rectangles, viewBoxWidth, actualHeight);
        
        // Create SVG container with viewBox for automatic scaling
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('class', 'segments-svg');
        svg.setAttribute('width', '100%');
        svg.setAttribute('height', `${actualHeight}`);
        svg.setAttribute('viewBox', `0 0 ${viewBoxWidth} ${actualHeight}`);
        svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
        svg.style.cssText = `
            display: block;
            margin-top: 20px;
            min-height: ${isMobile ? '300px' : '400px'};
        `;
        
        // All styles are defined in segment-chart.css and print.css
        
        // Render each segment as flip-able card
        rectangles.forEach((rect, index) => {
            // Create foreign object for HTML content (flip cards)
            const foreignObject = document.createElementNS('http://www.w3.org/2000/svg', 'foreignObject');
            foreignObject.setAttribute('x', rect.x);
            foreignObject.setAttribute('y', rect.y);
            foreignObject.setAttribute('width', rect.width);
            foreignObject.setAttribute('height', rect.height);
            
            // Create flip card HTML structure
            const flipCard = document.createElement('div');
            flipCard.className = 'segment-flip-card';
            flipCard.setAttribute('data-segment-index', index);
            flipCard.setAttribute('data-segment-name', rect.segment.originalName);
            
            const flipCardInner = document.createElement('div');
            flipCardInner.className = 'segment-flip-card-inner';
            
            // Front face (segment name)
            const frontFace = document.createElement('div');
            frontFace.className = 'segment-flip-card-front';
            frontFace.style.cssText = `
                background: ${rect.segment.color};
                color: rgba(255, 255, 255, 0.9);
                text-align: center;
                display: flex;
                align-items: center;
                justify-content: center;
                padding: 8px;
                box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
            `;
            
            // Handle text wrapping for front face
            if (rect.segment.name.includes(' / ') && rect.width < 150) {
                const parts = rect.segment.name.split(' / ');
                frontFace.innerHTML = `
                    <div style="line-height: 1.2;">
                        <div>${parts[0]} /</div>
                        <div>${parts[1]}</div>
                    </div>
                `;
            } else {
                frontFace.textContent = rect.segment.name;
            }
            
            // Back face (score and percentage) - keep the original color
            const backFace = document.createElement('div');
            backFace.className = 'segment-flip-card-back';
            backFace.style.cssText = `
                background: ${rect.segment.color};
                color: rgba(255, 255, 255, 0.9);
                line-height: 1.3;
                text-align: center;
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                padding: 8px;
                box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
            `;
            backFace.innerHTML = `
                <div class="segment-score">${rect.segment.rawScore} pontos</div>
                <div class="segment-percentage">${rect.segment.percentage}%</div>
                <div class="segment-tag" style="color: ${rect.segment.color};">${rect.segment.tag}</div>
            `;
            
            // Assemble the flip card
            flipCardInner.appendChild(frontFace);
            flipCardInner.appendChild(backFace);
            flipCard.appendChild(flipCardInner);
            foreignObject.appendChild(flipCard);
            
            // Add click event handler to flip the card
            flipCard.addEventListener('click', (e) => {
                e.stopPropagation();
                this.handleSegmentClick(rect.segment, flipCard);
            });
            
            // Set initial opacity for animation (will be animated when scrolled into view)
            if (!this.isPrintMode) {
                flipCard.style.opacity = '0';
            }
            
            svg.appendChild(foreignObject);
        });
        
        
        chartContainer.appendChild(svg);
        this.container.appendChild(chartContainer);
        
    }
    
    
    calculateTreemapLayout(segments, totalScore, width, height) {
        
        const rectangles = [];
        const gap = 12; // Gap between segments
        const totalArea = width * height;
        
        // Special case: when total score is 0, create equal-sized grid layout
        if (totalScore <= 0 || isNaN(totalScore)) {
            return this.createEqualGridLayout(segments, width, height, gap);
        }
        
        // Calculate area for each segment proportional to its score
        const segmentsWithArea = segments.map(segment => {
            const area = (segment.rawScore / totalScore) * totalArea;
            return { ...segment, area };
        });
        
        // Use the dimensions passed in directly (no conditional logic)
        // Mobile will pass smaller dimensions, desktop/print pass 800x600
        const finalContainerWidth = width;
        const finalContainerHeight = height;
        
        // Use hierarchical treemap with strict boundary constraints
        const hierarchicalRectangles = this.hierarchicalTreemap(segmentsWithArea, 0, 0, finalContainerWidth, finalContainerHeight, gap);
        rectangles.push(...hierarchicalRectangles);
        
        // Calculate actual height needed
        const actualHeight = rectangles.length > 0 ? Math.max(...rectangles.map(r => r.y + r.height)) + gap : finalContainerHeight;
        
        
        return { rectangles, actualHeight };
    }
    
    /**
     * Create equal-sized grid layout when all segments have zero scores
     */
    createEqualGridLayout(segments, width, height, gap) {
        const rectangles = [];
        const numSegments = segments.length;
        
        if (numSegments === 0) {
            return { rectangles: [], actualHeight: height };
        }
        
        // Calculate grid dimensions (aim for roughly square grid)
        const cols = Math.ceil(Math.sqrt(numSegments));
        const rows = Math.ceil(numSegments / cols);
        
        // Calculate cell size
        const availableWidth = width - (gap * (cols - 1));
        const availableHeight = height - (gap * (rows - 1));
        const cellWidth = Math.floor(availableWidth / cols);
        const cellHeight = Math.floor(availableHeight / rows);
        
        // Layout segments in grid
        segments.forEach((segment, index) => {
            const row = Math.floor(index / cols);
            const col = index % cols;
            
            rectangles.push({
                x: col * (cellWidth + gap),
                y: row * (cellHeight + gap),
                width: cellWidth,
                height: cellHeight,
                segment: segment
            });
        });
        
        // Calculate actual height needed
        const actualHeight = rectangles.length > 0 
            ? Math.max(...rectangles.map(r => r.y + r.height)) + gap 
            : height;
        
        return { rectangles, actualHeight };
    }
    
    /**
     * Prioritize specific segments: Cabeça and Mente in first row, Emoções in second row
     */
    prioritizeSegments(segments) {
        // Define priority segments for specific rows
        const firstRowPriority = ['Cabeça', 'Mente'];
        const secondRowPriority = ['Emoções'];
        
        // Sort all segments by score (highest first)
        const allSegments = [...segments].sort((a, b) => b.rawScore - a.rawScore);
        
        // Build first row (5 segments): Cabeça, Mente + 3 highest-scoring others
        const firstRow = [];
        const secondRow = [];
        const remaining = [];
        
        // Add Cabeça and Mente to first row
        firstRowPriority.forEach(priorityName => {
            const segment = allSegments.find(seg => 
                (seg.name || seg.originalName) === priorityName
            );
            if (segment) {
                firstRow.push(segment);
            }
        });
        
        // Add other high-scoring segments to complete first row (5 total)
        allSegments.forEach(segment => {
            const segmentName = segment.name || segment.originalName || '';
            if (!firstRowPriority.includes(segmentName) && firstRow.length < 5) {
                firstRow.push(segment);
            }
        });
        
        // Add Emoções to second row
        const emocoesSegment = allSegments.find(seg => 
            (seg.name || seg.originalName) === 'Emoções'
        );
        if (emocoesSegment && !firstRow.includes(emocoesSegment)) {
            secondRow.push(emocoesSegment);
        }
        
        // Add other segments to complete second row (5 total)
        allSegments.forEach(segment => {
            const segmentName = segment.name || segment.originalName || '';
            if (!firstRowPriority.includes(segmentName) && 
                !secondRowPriority.includes(segmentName) && 
                !firstRow.includes(segment) && 
                secondRow.length < 5) {
                secondRow.push(segment);
            }
        });
        
        // Add remaining segments
        allSegments.forEach(segment => {
            if (!firstRow.includes(segment) && !secondRow.includes(segment)) {
                remaining.push(segment);
            }
        });
        
        // Combine: first row (5), second row (5), then remaining
        const result = [...firstRow, ...secondRow, ...remaining];
        
        
        return result;
    }
    
    /**
     * Hierarchical treemap algorithm that organizes segments from biggest to smallest
     * Creates the structure where largest segments get prominent positions
     */
    hierarchicalTreemap(segments, x, y, width, height, gap) {
        if (segments.length === 0) return [];
        
        // Sort segments by area (largest first) for hierarchical positioning
        const sortedSegments = [...segments].sort((a, b) => b.area - a.area);
        
        const rectangles = [];
        const totalArea = segments.reduce((sum, seg) => sum + seg.area, 0);
        
        // Guard against invalid total area
        if (totalArea <= 0 || isNaN(totalArea)) {
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('Invalid total area in hierarchicalTreemap:', totalArea);
            return [];
        }
        
        // Use full container area (no gap reduction)
        const availableArea = width * height;
        
        // Scale segments to fit available area perfectly
        const scaleFactor = availableArea / totalArea;
        
        // Guard against invalid scale factor
        if (isNaN(scaleFactor) || scaleFactor <= 0) {
            (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn('Invalid scale factor:', scaleFactor);
            return [];
        }
        
        const scaledSegments = sortedSegments.map(seg => ({
            ...seg,
            scaledArea: seg.area * scaleFactor
        }));
        
        // Use recursive hierarchical layout with strict bounds
        this.layoutHierarchically(scaledSegments, x, y, width, height, gap, rectangles, width, height);
        
        return rectangles;
    }
    
    /**
     * Recursive hierarchical layout algorithm with strict boundary constraints
     */
    layoutHierarchically(segments, x, y, width, height, gap, rectangles, maxWidth, maxHeight) {
        if (segments.length === 0) return;
        if (segments.length === 1) {
            // Ensure single rectangle doesn't exceed bounds
            const rectWidth = Math.min(width, maxWidth - x);
            const rectHeight = Math.min(height, maxHeight - y);
            
            rectangles.push({
                x: x,
                y: y,
                width: rectWidth,
                height: rectHeight,
                segment: segments[0]
            });
            return;
        }
        
        // Find the best split point to create a hierarchical layout
        const splitIndex = this.findBestSplit(segments, width, height);
        
        if (splitIndex === 0 || splitIndex === segments.length) {
            // If no good split found, use squarified approach
            this.squarifiedLayout(segments, x, y, width, height, gap, rectangles, maxWidth, maxHeight);
            return;
        }
        
        // Split segments into two groups
        const leftGroup = segments.slice(0, splitIndex);
        const rightGroup = segments.slice(splitIndex);
        
        // Calculate areas for each group
        const leftArea = leftGroup.reduce((sum, seg) => sum + seg.scaledArea, 0);
        const rightArea = rightGroup.reduce((sum, seg) => sum + seg.scaledArea, 0);
        const totalArea = leftArea + rightArea;
        
        // Determine split direction (vertical or horizontal)
        const shouldSplitVertically = width > height;
        
        if (shouldSplitVertically) {
            // Vertical split: left and right
            const leftWidth = (leftArea / totalArea) * width;
            const rightWidth = width - leftWidth - gap;
            
            // Ensure right group doesn't exceed bounds
            const constrainedRightWidth = Math.min(rightWidth, maxWidth - (x + leftWidth + gap));
            const constrainedLeftWidth = Math.min(leftWidth, maxWidth - x);
            
            // Layout left group
            this.layoutHierarchically(leftGroup, x, y, constrainedLeftWidth, height, gap, rectangles, maxWidth, maxHeight);
            
            // Layout right group
            this.layoutHierarchically(rightGroup, x + leftWidth + gap, y, constrainedRightWidth, height, gap, rectangles, maxWidth, maxHeight);
        } else {
            // Horizontal split: top and bottom
            const topHeight = (leftArea / totalArea) * height;
            const bottomHeight = height - topHeight - gap;
            
            // Ensure bottom group doesn't exceed bounds
            const constrainedBottomHeight = Math.min(bottomHeight, maxHeight - (y + topHeight + gap));
            
            // Layout top group
            this.layoutHierarchically(leftGroup, x, y, width, topHeight, gap, rectangles, maxWidth, maxHeight);
            
            // Layout bottom group
            this.layoutHierarchically(rightGroup, x, y + topHeight + gap, width, constrainedBottomHeight, gap, rectangles, maxWidth, maxHeight);
        }
    }
    
    /**
     * Find the best split point for hierarchical layout
     */
    findBestSplit(segments, width, height) {
        const totalArea = segments.reduce((sum, seg) => sum + seg.scaledArea, 0);
        let bestSplit = 0;
        let bestRatio = Infinity;
        
        // Try different split points
        for (let i = 1; i < segments.length; i++) {
            const leftArea = segments.slice(0, i).reduce((sum, seg) => sum + seg.scaledArea, 0);
            const rightArea = totalArea - leftArea;
            
            // Calculate aspect ratios for both groups
            const leftRatio = this.calculateAspectRatio(leftArea, width, height, true);
            const rightRatio = this.calculateAspectRatio(rightArea, width, height, true);
            
            // Use the worst aspect ratio as the metric
            const worstRatio = Math.max(leftRatio, rightRatio);
            
            if (worstRatio < bestRatio) {
                bestRatio = worstRatio;
                bestSplit = i;
            }
        }
        
        return bestSplit;
    }
    
    /**
     * Calculate aspect ratio for a given area and container dimensions
     */
    calculateAspectRatio(area, width, height, isVerticalSplit) {
        if (area <= 0 || width <= 0 || height <= 0) return Infinity;
        
        if (isVerticalSplit) {
            const segmentWidth = area / height;
            if (segmentWidth <= 0 || height <= 0) return Infinity;
            return Math.max(segmentWidth / height, height / segmentWidth);
        } else {
            const segmentHeight = area / width;
            if (segmentHeight <= 0 || width <= 0) return Infinity;
            return Math.max(width / segmentHeight, segmentHeight / width);
        }
    }
    
    /**
     * Fallback squarified layout for when hierarchical split doesn't work well
     */
    squarifiedLayout(segments, x, y, width, height, gap, rectangles, maxWidth, maxHeight) {
        // Simple row-based layout with better proportions
        let currentY = y;
        let currentRow = [];
        let currentRowArea = 0;
        
        segments.forEach((segment, index) => {
            currentRow.push(segment);
            currentRowArea += segment.scaledArea;
            
            const isLastSegment = index === segments.length - 1;
            const nextSegment = segments[index + 1];
            const currentRowHeight = currentRowArea / width;
            
            // Finish row if it's the last segment or adding next would make it too tall
            const shouldFinishRow = isLastSegment || 
                (nextSegment && currentRowHeight > height * 0.4);
            
            if (shouldFinishRow) {
                // Layout current row
                const rowHeight = width > 0 ? currentRowArea / width : 0;
                
                // Skip row if height is invalid
                if (rowHeight <= 0 || isNaN(rowHeight)) {
                    currentRow = [];
                    currentRowArea = 0;
                    return;
                }
                
                let currentX = x;
                
                currentRow.forEach(seg => {
                    const segWidth = rowHeight > 0 ? seg.scaledArea / rowHeight : 0;
                    
                    // Skip segment if width is invalid
                    if (segWidth <= 0 || isNaN(segWidth)) {
                        return;
                    }
                    
                    // Ensure segment doesn't exceed bounds
                    const constrainedWidth = Math.min(segWidth, maxWidth - currentX);
                    const constrainedHeight = Math.min(rowHeight, maxHeight - currentY);
                    
                    rectangles.push({
                        x: currentX,
                        y: currentY,
                        width: constrainedWidth,
                        height: constrainedHeight,
                        segment: seg
                    });
                    currentX += constrainedWidth + gap;
                });
                
                // Move to next row
                currentY += rowHeight + gap;
                currentRow = [];
                currentRowArea = 0;
            }
        });
    }
    
    /**
     * Validate and fix rectangles to ensure they fit within bounds
     */
    validateAndFixRectangles(rectangles, containerWidth, containerHeight) {
        rectangles.forEach((rect, index) => {
            // First, sanitize NaN and negative values
            rect.x = isNaN(rect.x) || rect.x < 0 ? 0 : rect.x;
            rect.y = isNaN(rect.y) || rect.y < 0 ? 0 : rect.y;
            rect.width = isNaN(rect.width) || rect.width <= 0 ? 50 : rect.width; // Minimum width
            rect.height = isNaN(rect.height) || rect.height <= 0 ? 50 : rect.height; // Minimum height
            
            // Check if rectangle is outside bounds
            if (rect.x < 0 || rect.y < 0 || 
                rect.x + rect.width > containerWidth || 
                rect.y + rect.height > containerHeight) {
                
                (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn(`Rectangle ${index} is outside bounds:`, rect);
                (window.debugLogger && window.debugLogger.warn) && window.debugLogger.warn(`Container bounds: ${containerWidth}x${containerHeight}`);
                
                // Fix positioning
                rect.x = Math.max(0, Math.min(rect.x, containerWidth - rect.width));
                rect.y = Math.max(0, Math.min(rect.y, containerHeight - rect.height));
                
                // Fix dimensions if needed
                if (rect.x + rect.width > containerWidth) {
                    rect.width = containerWidth - rect.x;
                }
                if (rect.y + rect.height > containerHeight) {
                    rect.height = containerHeight - rect.y;
                }
                
            }
        });
    }
    
    
    addEventListeners() {
        // SVG with viewBox handles scaling automatically, no need to re-render on resize
        // Keep this method for future enhancements if needed
    }
    
    setupIntersectionObserver() {
        // Use this.container so each instance observes its own element (compare view has multiple charts)
        const container = this.container;
        if (!container) return;

        const triggerAnimation = () => {
            if (this.animationTriggered) return;
            this.animationTriggered = true;
            this.animateSegments();
        };

        // If already in view (e.g. first card or compare view), animate immediately after paint
        const rect = container.getBoundingClientRect();
        const inView = rect.top < (typeof window !== 'undefined' ? window.innerHeight : 800) && rect.bottom > 0;
        if (inView && rect.width > 0) {
            requestAnimationFrame(() => triggerAnimation());
            return;
        }

        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    triggerAnimation();
                    observer.unobserve(entry.target);
                }
            });
        }, {
            threshold: 0.05, // Trigger when 5% visible (fixes compare view cards below fold)
            rootMargin: '0px'
        });

        observer.observe(container);
    }
    
    animateSegments() {
        // Animate each segment with staggered appearance (scope to this chart's container)
        const root = this.container;
        const flipCards = root ? root.querySelectorAll('.segment-flip-card') : [];
        flipCards.forEach((flipCard, index) => {
            if (!this.isPrintMode) {
                flipCard.style.opacity = '0';
                flipCard.style.animation = `segmentFadeIn 0.6s ease-out ${0.1 + index * 0.1}s forwards`;
            }
        });
    }
    
    
    handleSegmentClick(segment, flipCardElement) {
        
        if (flipCardElement) {
            // Toggle flip state
            flipCardElement.classList.toggle('flipped');
            
            // Optional: Add haptic feedback for mobile devices
            if (navigator.vibrate) {
                navigator.vibrate(50); // Short vibration
            }
            
            // Optional: Add sound effect (if desired)
            // You can add audio feedback here if needed
            
        }
    }
    
    
    
    debounce(func, wait) {
        let timeout;
        return function executedFunction(...args) {
            const later = () => {
                clearTimeout(timeout);
                func(...args);
            };
            clearTimeout(timeout);
            timeout = setTimeout(later, wait);
        };
    }
    
    // Public method to update data
    updateData(newSegmentData) {
        this.segmentData = newSegmentData;
        this.calculateSegmentSizes();
        this.renderChart();
    }
    
    // Public method to destroy the chart
    destroy() {
        if (this.container) {
            this.container.innerHTML = '';
        }
    }
}


