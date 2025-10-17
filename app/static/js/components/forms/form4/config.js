// Form4 (DASS-21) Gauge Chart Configuration
export const form4GaugeConfig = {
    maxScore: 42, // Maximum possible score for each subscale (after multiplication by 2)
    showLabels: false, // Hide "Bom" and "Ruim" labels like form2
    showTable: false, // Hide individual table since we'll show a shared one
    showDescriptionText: false, // Hide description text in score-title-container
    
    // DASS-21 severity levels for each subscale
    levels: [
        {
            range: [0, 9],
            color: '#4CAF50', // Green - Normal
            label: 'Normal',
            description: 'Nível normal'
        },
        {
            range: [10, 12],
            color: '#8BC34A', // Light Green - Mild
            label: 'Leve',
            description: 'Nível leve'
        },
        {
            range: [13, 20],
            color: '#FF9800', // Orange - Moderate
            label: 'Moderado',
            description: 'Nível moderado'
        },
        {
            range: [21, 27],
            color: '#F44336', // Red - Severe
            label: 'Severo',
            description: 'Nível severo'
        },
        {
            range: [28, 42],
            color: '#9C27B0', // Purple - Extremely Severe
            label: 'Extremamente Severo',
            description: 'Nível extremamente severo'
        }
    ]
};

// Form4 Anxiety Gauge Configuration (different thresholds)
export const form4AnxietyGaugeConfig = {
    maxScore: 42,
    showLabels: false, // Hide "Bom" and "Ruim" labels like form2
    showTable: false, // Hide individual table since we'll show a shared one
    showDescriptionText: false, // Hide description text in score-title-container
    
    levels: [
        {
            range: [0, 6],
            color: '#4CAF50', // Green - Normal
            label: 'Normal',
            description: 'Nível normal'
        },
        {
            range: [7, 9],
            color: '#8BC34A', // Light Green - Mild
            label: 'Leve',
            description: 'Nível leve'
        },
        {
            range: [10, 14],
            color: '#FF9800', // Orange - Moderate
            label: 'Moderado',
            description: 'Nível moderado'
        },
        {
            range: [15, 19],
            color: '#F44336', // Red - Severe
            label: 'Severo',
            description: 'Nível severo'
        },
        {
            range: [20, 42],
            color: '#9C27B0', // Purple - Extremely Severe
            label: 'Extremamente Severo',
            description: 'Nível extremamente severo'
        }
    ]
};

// Form4 Stress Gauge Configuration (different thresholds)
export const form4StressGaugeConfig = {
    maxScore: 42,
    showLabels: false, // Hide "Bom" and "Ruim" labels like form2
    showTable: false, // Hide individual table since we'll show a shared one
    showDescriptionText: false, // Hide description text in score-title-container
    
    levels: [
        {
            range: [0, 10],
            color: '#4CAF50', // Green - Normal
            label: 'Normal',
            description: 'Nível normal'
        },
        {
            range: [11, 18],
            color: '#8BC34A', // Light Green - Mild
            label: 'Leve',
            description: 'Nível leve'
        },
        {
            range: [19, 26],
            color: '#FF9800', // Orange - Moderate
            label: 'Moderado',
            description: 'Nível moderado'
        },
        {
            range: [27, 34],
            color: '#F44336', // Red - Severe
            label: 'Severo',
            description: 'Nível severo'
        },
        {
            range: [35, 42],
            color: '#9C27B0', // Purple - Extremely Severe
            label: 'Extremamente Severo',
            description: 'Nível extremamente severo'
        }
    ]
};

// Shared DASS-21 severity levels for the unified table
export const form4SharedLevels = [
    {
        range: [0, 9],
        color: '#4CAF50', // Green - Normal
        label: 'Normal',
        description: 'Nível normal'
    },
    {
        range: [10, 12],
        color: '#8BC34A', // Light Green - Mild
        label: 'Leve',
        description: 'Nível leve'
    },
    {
        range: [13, 20],
        color: '#FF9800', // Orange - Moderate
        label: 'Moderado',
        description: 'Nível moderado'
    },
    {
        range: [21, 27],
        color: '#F44336', // Red - Severe
        label: 'Severo',
        description: 'Nível severo'
    },
    {
        range: [28, 42],
        color: '#9C27B0', // Purple - Extremely Severe
        label: 'Extremamente Severo',
        description: 'Nível extremamente severo'
    }
];
