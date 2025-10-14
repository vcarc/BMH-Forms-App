// Form3 (Rastreamento Metabólico) Gauge Chart Configuration
export const form3GaugeConfig = {
    maxScore: 264, // 66 questions * 4 points max
    showLabels: true, // Enable Bom/Ruim labels for Form3
    
    levels: [
        {
            range: [0, 19],
            color: '#4CAF50', // Green
            label: '< 20',
            description: 'Pessoas mais saudáveis, com menor chance de terem hipersensibilidades'
        },
        {
            range: [20, 30],
            color: '#FF9800', // Orange
            label: '> 30',
            description: 'Indicativo de existência de hipersensibilidades'
        },
        {
            range: [31, 100],
            color: '#F44336', // Red
            label: '> 40',
            description: 'Absoluta certeza da existência de hipersensibilidade'
        },
        {
            range: [101, 264],
            color: '#9C27B0', // Purple
            label: '> 100',
            description: 'Pessoas com saúde muito ruim - alta dificuldade para executar tarefas diárias, pode estar associado à presença de outras doenças crônicas e degenerativas'
        }
    ]
};

// Form3 Segment Chart Configuration
export const form3SegmentConfig = {
    // Segment color mapping based on raw point scores
    colorLevels: [
        {
            threshold: 10,
            color: '#DC2626', // Red - High clinical relevance
            tag: 'Alta Relevância'
        },
        {
            threshold: 7,
            color: '#EA580C', // Orange - Moderate clinical relevance
            tag: 'Relevância Moderada'
        },
        {
            threshold: 4,
            color: '#D97706', // Yellow - Requires attention
            tag: 'Atenção Necessária'
        },
        {
            threshold: 0,
            color: '#16A34A', // Green - Low clinical relevance
            tag: 'Baixa Relevância'
        }
    ],
    
    // Size configuration
    sizeConfig: {
        baseSize: 120,    // Minimum size for segments
        maxSize: 280,     // Maximum size for segments
        sizeMultiplier: 1.2 // Multiplier for size calculation
    },
    
    // Animation settings
    animation: {
        duration: 600,    // Animation duration in ms
        stagger: 100,     // Stagger delay between segments in ms
        easing: 'ease-out'
    },
    
    // Responsive breakpoints
    responsive: {
        mobile: 480,
        tablet: 768,
        desktop: 1024
    }
};
