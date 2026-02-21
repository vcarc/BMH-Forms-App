/**
 * Comparison chart config by form type.
 * Single source for ComparisonLineCharts config (readinessStages, subscales, chartLevels).
 * Used by the comparison view to init line charts without per-form script blocks.
 */

import ComparisonLineCharts from './ComparisonLineCharts.js';
import { form1RadarConfig, form1ReadinessConfig } from './forms/form1/config.js';
import { form2GaugeConfig, form2CategoryConfig } from './forms/form2/config.js';
import { form3GaugeConfig, form3SegmentConfig } from './forms/form3/config.js';
import { form4GaugeConfig, form4AnxietyGaugeConfig, form4StressGaugeConfig } from './forms/form4/config.js';

export function getComparisonChartConfig(formName) {
    switch (formName) {
        case 'form1':
            return { ...form1RadarConfig, readinessStages: form1ReadinessConfig.stages };
        case 'form2':
            return {
                readinessStages: form2GaugeConfig.levels,
                subscales: form2CategoryConfig.categories
            };
        case 'form3':
            return {
                readinessStages: form3GaugeConfig.levels,
                subscales: form3SegmentConfig.segments
            };
        case 'form4':
            return {
                chartLevels: {
                    depression: form4GaugeConfig.levels,
                    anxiety: form4AnxietyGaugeConfig.levels,
                    stress: form4StressGaugeConfig.levels
                }
            };
        default:
            return {};
    }
}

function initComparisonLineCharts() {
    const section = document.getElementById('comparison-chart-section');
    const dataEl = document.getElementById('comparison-chart-data');
    if (!section || !dataEl) return;
    const formName = section.getAttribute('data-form-name');
    if (!formName) return;
    try {
        const chartData = JSON.parse(dataEl.textContent || 'null');
        if (!chartData) return;
        const config = getComparisonChartConfig(formName);
        new ComparisonLineCharts(section, chartData, config);
    } catch (e) {
        console.error('ComparisonLineCharts init:', e);
    }
}

document.addEventListener('DOMContentLoaded', initComparisonLineCharts);
