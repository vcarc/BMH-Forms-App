/**
 * ComparisonLineCharts - Renders comparison line charts for comparison view.
 * Data shape:
 *   - total + detailed: { total?: { label, y_max, dates, values }, detailed?: { y_max, dates, series } }
 *   - charts (Form4): { charts: [ { key, label, y_max, dates, values, integer_scale? } ] }
 * Config: readinessStages (total), subscales (detailed), or chartLevels[key] (per-chart levels for charts mode).
 */

const PADDING_BASE = { top: 24, right: 24, bottom: 40, left: 26 };
const AXIS_GAP = 8; // space between y-axis numbers and start of chart line
// So left edge of Y-axis labels aligns with card title: padding.left = 8 + textWidth (text has text-anchor="end" at x=-8)
const AXIS_LABEL_CHAR_WIDTH = 8;
const AXIS_LABEL_END_GAP = 8; // gap from end of label to axis line
const STROKE_WIDTH = 2.5;
const POINT_R = 5;
const CHART_HEIGHT = 240;
const GRID_COLOR = '#eef0f3';
const AXIS_COLOR = '#4b5563';
const FALLBACK_LINE_COLOR = '#4b5563';
let gradientIdCounter = 0;

// Resolve readiness stage color from config (form1ReadinessConfig.stages) – single source of truth
function getReadinessColorFromStages(score, stages) {
    if (!stages || !stages.length) return '#6b7280';
    const v = Number(score);
    for (let i = 0; i < stages.length; i++) {
        const [lo, hi] = stages[i].range;
        const min = lo === -Infinity ? -Infinity : lo;
        const max = hi === Infinity ? Infinity : hi;
        if (v >= min && v <= max) return stages[i].color;
    }
    return stages[stages.length - 1].color;
}

// Subscale line color: readiness stages by label; Manutenção uses its own color from config
function getReadinessColorForLabel(label, stages, maintenanceColor) {
    if (label === 'Manutenção' && maintenanceColor) return maintenanceColor;
    if (!stages || !stages.length) return '#6b7280';
    const stage = stages.find((st) => st.label === label);
    return stage ? stage.color : '#6b7280';
}

export default class ComparisonLineCharts {
    constructor(sectionElement, chartData, seriesConfig) {
        this.section = sectionElement;
        this.data = chartData;
        this.seriesConfig = seriesConfig || {};
        if (!this.section || !this.data) return;
        this.totalCanvas = this.section.querySelector('#comparison-chart-total-canvas');
        this.detailedCanvas = this.section.querySelector('#comparison-chart-detailed-canvas');
        this.totalLegend = this.section.querySelector('#comparison-chart-total-legend');
        this.detailedLegend = this.section.querySelector('#comparison-chart-detailed-legend');
        if (this.data.charts && Array.isArray(this.data.charts) && this.data.charts.length > 0) {
            this.chartCanvases = this.data.charts.map((_, i) => this.section.querySelector(`#comparison-chart-${i}-canvas`));
            this.chartLegends = this.data.charts.map((_, i) => this.section.querySelector(`#comparison-chart-${i}-legend`));
            if (this.chartCanvases.some((c) => !c)) return;
        } else {
            if (!this.detailedCanvas) return;
            if (this.data.total && !this.totalCanvas) return;
        }
        this.observeResize();
        // Single deferred render so layout (clientWidth) is ready and we don't draw twice (avoids first-dot jump)
        requestAnimationFrame(() => this.render());
    }

    getSeriesLabel(key) {
        const sub = this.seriesConfig.subscales && this.seriesConfig.subscales[key];
        return sub ? sub.label : key;
    }

    getSeriesColor(key) {
        const sub = this.seriesConfig.subscales && this.seriesConfig.subscales[key];
        return sub ? sub.color : '#6b7280';
    }

    render() {
        if (this.data.charts && this.chartCanvases) {
            this.data.charts.forEach((chart, i) => {
                if (!chart.dates || !chart.values || !this.chartCanvases[i]) return;
                const integerScale = Boolean(chart.integer_scale);
                const stages = this.seriesConfig.chartLevels && this.seriesConfig.chartLevels[chart.key];
                this.renderLineChart(
                    this.chartCanvases[i],
                    chart.dates,
                    [chart.values],
                    chart.y_max,
                    [chart.label],
                    [FALLBACK_LINE_COLOR],
                    integerScale,
                    true,
                    stages || null
                );
                if (stages && stages.length && this.chartLegends[i]) {
                    this.renderLegendForStages(this.chartLegends[i], stages);
                } else if (this.chartLegends[i]) {
                    this.chartLegends[i].innerHTML = '';
                }
            });
            return;
        }
        if (this.data.total && this.data.total.dates && this.data.total.values && this.totalCanvas) {
            const integerScale = Boolean(this.data.total.integer_scale);
            this.renderLineChart(
                this.totalCanvas,
                this.data.total.dates,
                [this.data.total.values],
                this.data.total.y_max,
                [this.data.total.label],
                [this.seriesConfig.totalColor || FALLBACK_LINE_COLOR],
                integerScale,
                true,
                this.seriesConfig.readinessStages || null
            );
            if (this.seriesConfig.readinessStages && this.seriesConfig.readinessStages.length && this.totalLegend) {
                this.renderLegendForStages(this.totalLegend, this.seriesConfig.readinessStages);
            } else if (this.totalLegend) {
                this.totalLegend.innerHTML = '';
            }
        }
        if (this.data.detailed && this.data.detailed.dates && this.data.detailed.series && this.data.detailed.series.length && this.detailedCanvas) {
            const integerScale = Boolean(this.data.detailed.integer_scale);
            const labels = this.data.detailed.series.map(s => this.getSeriesLabel(s.key));
            const colors = this.data.detailed.series.map(s => this.getSeriesColor(s.key));
            const valuesList = this.data.detailed.series.map(s => s.values);
            this.renderLineChart(
                this.detailedCanvas,
                this.data.detailed.dates,
                valuesList,
                this.data.detailed.y_max,
                labels,
                colors,
                integerScale,
                false,
                null
            );
            this.renderLegend(labels, colors);
        }
    }

    renderTotalLegend(stages) {
        if (!this.totalLegend) return;
        this.renderLegendForStages(this.totalLegend, stages);
    }

    renderLegendForStages(legendEl, stages) {
        if (!legendEl || !stages || !stages.length) return;
        legendEl.innerHTML = stages.map((stage) =>
            `<span class="comparison-chart-legend-item" style="--legend-color:${stage.color}">
                <span class="comparison-chart-legend-dot"></span>
                <span class="comparison-chart-legend-label">${escapeHtml(stage.label)}</span>
            </span>`
        ).join('');
    }

    renderLegend(labels, colors) {
        if (!this.detailedLegend) return;
        this.detailedLegend.innerHTML = labels.map((label, i) =>
            `<span class="comparison-chart-legend-item" style="--legend-color:${colors[i]}">
                <span class="comparison-chart-legend-dot"></span>
                <span class="comparison-chart-legend-label">${escapeHtml(label)}</span>
            </span>`
        ).join('');
    }

    renderLineChart(container, dates, valuesList, yMax, labels, colors, integerScale, showAreaFill, stagesOverride = null) {
        const n = dates.length;
        if (n === 0) return;
        const w = Math.max(container.clientWidth || 0, 280);
        const h = CHART_HEIGHT;
        const yMaxVal = Math.max(yMax, ...valuesList.flat(), 0.01);
        const yTicks = this.computeYTicks(0, yMaxVal, integerScale);
        const longestTickLen = Math.max(0, ...yTicks.map((t) => String(formatTick(t, integerScale)).length));
        const labelWidth = longestTickLen * AXIS_LABEL_CHAR_WIDTH;
        const leftPadding = Math.max(18, AXIS_LABEL_END_GAP + labelWidth); // so left edge of numbers aligns with title (x=0)
        const padding = { ...PADDING_BASE, left: leftPadding };
        const chartW = w - padding.left - padding.right;
        const chartH = h - padding.top - padding.bottom;
        const plotLeft = AXIS_GAP;
        const plotWidth = chartW - AXIS_GAP;
        const yScale = chartH / yMaxVal;
        const xScale = n <= 1 ? plotWidth * 0.5 : plotWidth / Math.max(1, n - 1);
        const xOffset = plotLeft + (n <= 1 ? plotWidth / 2 : 0);
        const pathStrings = valuesList.map(values => this.buildPath(values, xScale, yScale, chartH, xOffset));
        const areaPath = showAreaFill && valuesList.length === 1
            ? this.buildAreaPath(valuesList[0], xScale, yScale, chartH, xOffset)
            : null;
        const pointsList = valuesList.map(values => this.buildPoints(values, xScale, yScale, chartH, xOffset));

        const readinessStages = stagesOverride != null ? stagesOverride : (this.seriesConfig.readinessStages || null);
        const useReadinessSegments = showAreaFill && valuesList.length === 1 && readinessStages && readinessStages.length;
        const gradId = 'comparison-chart-grad-' + (++gradientIdCounter);
        let defsContent;
        let linePathsContent;
        if (useReadinessSegments && n >= 2) {
            const values = valuesList[0];
            const points = pointsList[0];
            const segmentDefs = [];
            const segmentPaths = [];
            for (let s = 0; s < n - 1; s++) {
                const colorA = getReadinessColorFromStages(values[s], readinessStages);
                const colorB = getReadinessColorFromStages(values[s + 1], readinessStages);
                const x1 = points[s].x, y1 = points[s].y, x2 = points[s + 1].x, y2 = points[s + 1].y;
                const segId = `comparison-readiness-seg-${gradientIdCounter}-${s}`;
                if (colorA === colorB) {
                    segmentPaths.push(`<path d="M ${x1},${y1} L ${x2},${y2}" fill="none" stroke="${colorA}" stroke-width="${STROKE_WIDTH}" stroke-linecap="round" stroke-linejoin="round" class="comparison-chart-line" data-series="0"/>`);
                } else {
                    segmentDefs.push(`<linearGradient id="${segId}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="${colorA}"/><stop offset="1" stop-color="${colorB}"/></linearGradient>`);
                    segmentPaths.push(`<path d="M ${x1},${y1} L ${x2},${y2}" fill="none" stroke="url(#${segId})" stroke-width="${STROKE_WIDTH}" stroke-linecap="round" stroke-linejoin="round" class="comparison-chart-line" data-series="0"/>`);
                }
            }
            const areaGradId = 'comparison-chart-area-grad-' + gradientIdCounter;
            const areaFadeMaskId = 'comparison-chart-area-fade-mask-' + gradientIdCounter;
            const areaFadeGradId = 'comparison-chart-area-fade-grad-' + gradientIdCounter;
            const areaStops = points.map((p, i) => {
                const color = getReadinessColorFromStages(values[i], readinessStages);
                const offset = n > 1 ? i / (n - 1) : 0;
                return `<stop offset="${offset}" stop-color="${color}" stop-opacity="0.25"/>`;
            }).join('\n      ');
            defsContent = segmentDefs.join('\n    ') + `
    <linearGradient id="${areaGradId}" x1="${points[0].x}" y1="${points[0].y}" x2="${points[n - 1].x}" y2="${points[n - 1].y}" gradientUnits="userSpaceOnUse">
      ${areaStops}
    </linearGradient>
    <linearGradient id="${areaFadeGradId}" x1="0" y1="0" x2="0" y2="1" gradientUnits="objectBoundingBox">
      <stop offset="0" stop-color="white"/>
      <stop offset="1" stop-color="black"/>
    </linearGradient>
    <mask id="${areaFadeMaskId}" maskContentUnits="objectBoundingBox">
      <rect x="0" y="0" width="1" height="1" fill="url(#${areaFadeGradId})"/>
    </mask>`;
            linePathsContent = segmentPaths.join('\n    ');
        } else {
            defsContent = `
    <linearGradient id="${gradId}" x1="0" y1="1" x2="0" y2="0">
      <stop offset="0%" stop-color="${colors[0]}" stop-opacity="0.2"/>
      <stop offset="100%" stop-color="${colors[0]}" stop-opacity="0"/>
    </linearGradient>`;
            if (valuesList.length > 1 && n >= 2) {
                const multiSegmentPaths = [];
                for (let i = 0; i < valuesList.length; i++) {
                    const points = pointsList[i];
                    for (let s = 0; s < points.length - 1; s++) {
                        const p1 = points[s], p2 = points[s + 1];
                        multiSegmentPaths.push(`<path d="M ${p1.x},${p1.y} L ${p2.x},${p2.y}" fill="none" stroke="${colors[i]}" stroke-width="${STROKE_WIDTH}" stroke-linecap="round" stroke-linejoin="round" class="comparison-chart-line" data-series="${i}" data-segment="${s}"/>`);
                    }
                }
                linePathsContent = multiSegmentPaths.join('\n    ');
            } else {
                linePathsContent = pathStrings.map((path, i) => `
    <path d="${path}" fill="none" stroke="${colors[i]}" stroke-width="${STROKE_WIDTH}" stroke-linecap="round" stroke-linejoin="round" class="comparison-chart-line" data-series="${i}"/>`).join('');
            }
        }
        const areaFillRef = areaPath ? (useReadinessSegments && n >= 2 ? `url(#comparison-chart-area-grad-${gradientIdCounter})` : `url(#${gradId})`) : null;
        const areaMaskRef = areaPath && useReadinessSegments && n >= 2 ? `url(#comparison-chart-area-fade-mask-${gradientIdCounter})` : null;
        const svg = `
<svg class="comparison-line-chart-svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid meet">
  <defs>
    ${defsContent}
  </defs>
  <g transform="translate(${padding.left},${padding.top})">
    ${yTicks.map((tick) => `
    <line x1="${plotLeft}" y1="${chartH - tick * yScale}" x2="${chartW}" y2="${chartH - tick * yScale}" class="comparison-chart-grid-line" stroke="${GRID_COLOR}" stroke-width="1"/>
    <text x="-8" y="${chartH - tick * yScale + 5}" class="comparison-chart-axis-label" text-anchor="end" fill="${AXIS_COLOR}">${formatTick(tick, integerScale)}</text>
    `).join('')}
    ${dates.map((d, i) => `
    <text x="${plotLeft + (n <= 1 ? plotWidth / 2 : i * (plotWidth / Math.max(1, n - 1)))}" y="${chartH + 22}" class="comparison-chart-axis-label comparison-chart-x-label" text-anchor="middle" fill="${AXIS_COLOR}">${escapeHtml(formatDateLabel(d))}</text>
    `).join('')}
    ${areaPath ? `<path d="${areaPath}" fill="${areaFillRef}" ${areaMaskRef ? `mask="${areaMaskRef}"` : ''} class="comparison-chart-area"/>` : ''}
    ${linePathsContent}
    ${pointsList.map((points, i) => points.map((p, j) => {
      const value = valuesList[i][j];
      const date = dates[j];
      const valueStr = formatPointValue(value, integerScale);
      const pointStroke = useReadinessSegments ? getReadinessColorFromStages(value, readinessStages) : colors[i];
      const label = labels[i] || '';
      return `
    <circle cx="${p.x}" cy="${p.y}" r="${POINT_R}" fill="white" stroke="${pointStroke}" stroke-width="2" class="comparison-chart-point${i === 0 && j === 0 ? ' comparison-chart-point-first' : ''}" data-series="${i}" data-point-index="${j}" data-value="${escapeHtml(valueStr)}" data-date="${escapeHtml(date)}" data-label="${escapeHtml(label)}" data-cx="${p.x}" data-cy="${p.y}" tabindex="0" role="button" aria-label="${escapeHtml(label ? label + ': ' + valueStr : valueStr)}"/>
    `;
    }).join('')).join('')}
  </g>
</svg>`;
        container.innerHTML = svg;
        this.animateChart(container, !!areaPath, valuesList.length);
        this.setupTooltips(container);
    }

    animateChart(container, hasArea, seriesCount) {
        const multiSeries = seriesCount > 1;
        const SERIES_STAGGER_S = 1.6;
        const LINE_DELAY_IN_SERIES_S = 0.35;
        const LINE_DRAW_DURATION_S = 1.1;
        const OTHER_POINTS_DELAY_IN_SERIES_S = LINE_DELAY_IN_SERIES_S + LINE_DRAW_DURATION_S;

        const lines = container.querySelectorAll('.comparison-chart-line');
        const readinessSegments = !multiSeries && lines.length > 1;
        lines.forEach((path, i) => {
            const len = path.getTotalLength();
            path.style.strokeDasharray = len;
            path.style.strokeDashoffset = len;
            path.classList.add('comparison-chart-line-animate');
            if (multiSeries) {
                const seriesIndex = parseInt(path.getAttribute('data-series'), 10) || 0;
                const segmentIndex = parseInt(path.getAttribute('data-segment'), 10) || 0;
                const delay = seriesIndex * SERIES_STAGGER_S + LINE_DELAY_IN_SERIES_S + segmentIndex * LINE_DRAW_DURATION_S;
                path.style.animationDelay = `${delay}s`;
            } else if (readinessSegments) {
                path.style.animationDelay = `${LINE_DELAY_IN_SERIES_S + i * LINE_DRAW_DURATION_S}s`;
            }
        });

        const area = container.querySelector('.comparison-chart-area');
        const pointCount = readinessSegments ? container.querySelectorAll('.comparison-chart-point[data-series="0"]').length : 0;
        if (area && hasArea) {
            area.style.opacity = '0';
            area.classList.add('comparison-chart-area-animate');
            if (readinessSegments && pointCount > 0) {
                const areaDelayS = LINE_DELAY_IN_SERIES_S + (pointCount - 1) * LINE_DRAW_DURATION_S;
                area.style.animationDelay = `${areaDelayS}s`;
            }
        }

        const allPoints = container.querySelectorAll('.comparison-chart-point');
        allPoints.forEach((el) => {
            const isFirst = el.classList.contains('comparison-chart-point-first');
            const seriesIndex = parseInt(el.getAttribute('data-series'), 10) || 0;
            const pointIndex = parseInt(el.getAttribute('data-point-index'), 10) || 0;
            if (multiSeries) {
                const isFirstInSeries = pointIndex === 0;
                const delayS = isFirstInSeries
                    ? seriesIndex * SERIES_STAGGER_S
                    : seriesIndex * SERIES_STAGGER_S + LINE_DELAY_IN_SERIES_S + pointIndex * LINE_DRAW_DURATION_S;
                el.classList.add(isFirstInSeries && seriesIndex === 0 ? 'comparison-chart-point-first-animate' : 'comparison-chart-point-animate');
                el.style.animationDelay = `${delayS}s`;
            } else if (readinessSegments) {
                el.classList.add(isFirst ? 'comparison-chart-point-first-animate' : 'comparison-chart-point-animate');
                if (isFirst) {
                    el.style.animationDelay = '0s';
                } else {
                    el.style.animationDelay = `${LINE_DELAY_IN_SERIES_S + pointIndex * LINE_DRAW_DURATION_S}s`;
                }
            } else {
                if (isFirst) {
                    el.classList.add('comparison-chart-point-first-animate');
                } else {
                    el.classList.add('comparison-chart-point-animate');
                }
            }
        });
    }

    buildPath(values, xScale, yScale, chartH, xOffset = 0) {
        const n = values.length;
        if (n === 0) return '';
        const pts = values.map((v, i) => {
            const x = xOffset + i * xScale;
            const y = chartH - Number(v) * yScale;
            return `${x},${y}`;
        });
        return `M ${pts.join(' L ')}`;
    }

    buildAreaPath(values, xScale, yScale, chartH, xOffset = 0) {
        const n = values.length;
        if (n === 0) return '';
        const pts = values.map((v, i) => {
            const x = xOffset + i * xScale;
            const y = chartH - Number(v) * yScale;
            return `${x},${y}`;
        });
        const first = pts[0].split(',')[0];
        return `M ${first},${chartH} L ${pts.join(' L ')} L ${pts[pts.length - 1].split(',')[0]},${chartH} Z`;
    }

    buildPoints(values, xScale, yScale, chartH, xOffset = 0) {
        return values.map((v, i) => ({
            x: xOffset + i * xScale,
            y: chartH - Number(v) * yScale
        }));
    }

    computeYTicks(minVal, maxVal, integerScale) {
        if (integerScale) {
            const maxTick = Math.ceil(maxVal);
            const minTick = Math.floor(minVal);
            const range = maxTick - minTick || 1;
            const step = integerScaleStep(range);
            const ticks = [];
            for (let v = minTick; v <= maxTick; v += step) {
                ticks.push(v);
            }
            return ticks;
        }
        const range = maxVal - minVal || 1;
        const step = range / 5;
        const ticks = [];
        for (let i = 0; i <= 5; i++) ticks.push(minVal + i * step);
        return ticks;
    }

    setupTooltips(container) {
        let tooltip = container.querySelector('.comparison-chart-tooltip');
        if (!tooltip) {
            tooltip = document.createElement('div');
            tooltip.className = 'comparison-chart-tooltip';
            tooltip.setAttribute('role', 'tooltip');
            tooltip.setAttribute('aria-hidden', 'true');
            container.style.position = 'relative';
            container.appendChild(tooltip);
        }
        const circles = container.querySelectorAll('.comparison-chart-point');
        const allCircles = Array.from(container.querySelectorAll('.comparison-chart-point'));
        circles.forEach((circle) => {
            const show = () => {
                const cx = circle.getAttribute('data-cx');
                const cy = circle.getAttribute('data-cy');
                const samePosition = (cx != null && cy != null)
                    ? allCircles.filter((c) => c.getAttribute('data-cx') === cx && c.getAttribute('data-cy') === cy)
                    : [circle];
                const lines = samePosition.map((c) => {
                    const label = c.getAttribute('data-label') || '';
                    const value = c.getAttribute('data-value') || '';
                    return label ? `${label}: ${value}` : value;
                });
                tooltip.textContent = lines.join('\n');
                tooltip.setAttribute('aria-hidden', 'false');
                positionTooltip(tooltip, circle, container);
                tooltip.classList.add('comparison-chart-tooltip-visible');
            };
            const hide = () => {
                tooltip.classList.remove('comparison-chart-tooltip-visible');
                tooltip.setAttribute('aria-hidden', 'true');
            };
            circle.addEventListener('mouseenter', show);
            circle.addEventListener('mouseleave', hide);
            circle.addEventListener('focus', show);
            circle.addEventListener('blur', hide);
        });
    }

    observeResize() {
        const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => this.render()) : null;
        if (ro) ro.observe(this.section);
    }
}

function positionTooltip(tooltip, circle, container) {
    const cr = circle.getBoundingClientRect();
    const cont = container.getBoundingClientRect();
    const left = cr.left - cont.left + cr.width / 2;
    const top = cr.top - cont.top;
    const topThreshold = cont.height * 0.35;
    const showBelow = top < topThreshold;
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${top}px`;
    if (showBelow) {
        tooltip.style.transform = 'translate(-50%, 0) translateY(12px)';
    } else {
        tooltip.style.transform = 'translate(-50%, -100%) translateY(-8px)';
    }
}

function integerScaleStep(range) {
    if (range <= 0) return 1;
    let bestStep = 1;
    for (let step = 1; step <= range; step++) {
        if (range % step !== 0) continue;
        const numTicks = range / step + 1;
        if (numTicks >= 4 && numTicks <= 8) return step;
        if (numTicks >= 4) bestStep = step;
    }
    return bestStep;
}

function formatPointValue(val, integerScale) {
    const n = Number(val);
    if (integerScale || n === Math.floor(n)) return String(Math.round(n));
    return n.toFixed(1);
}

function formatTick(val, integerScale) {
    if (integerScale || val === Math.floor(val)) return String(Math.round(val));
    return val.toFixed(1);
}

function formatDateLabel(s) {
    if (!s) return '';
    if (s.length <= 12) return s;
    return s.slice(0, 10) + '…';
}

function escapeHtml(s) {
    const div = document.createElement('div');
    div.textContent = s;
    return div.innerHTML;
}
