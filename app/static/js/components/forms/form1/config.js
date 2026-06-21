// Form1 (Escala de Estágios de Mudança) Readiness Chart Configuration
export const form1ReadinessConfig = {
    max_score: 15, // Maximum possible readiness score
    
    stages: [
        {
            range: [-Infinity, 7.99],
            color: 'rgb(239, 68, 68)', // Red
            label: 'Pré-Contemplação',
            description: 'Estágio inicial - ainda não reconhece a necessidade de mudança'
        },
        {
            range: [8, 10.99],
            color: 'rgb(249, 115, 22)', // Orange
            label: 'Contemplação',
            description: 'Reconhece o problema e considera mudanças'
        },
        {
            range: [11, 13.99],
            color: 'rgb(59, 130, 246)', // Blue
            label: 'Preparação',
            description: 'Preparando-se para a ação ou mantendo mudanças'
        },
        {
            range: [14, 14],
            color: 'rgb(34, 197, 94)', // Green
            label: 'Ação',
            description: 'Ativamente implementando mudanças'
        }
    ]
};

// Form1 Radar Chart Configuration
export const form1RadarConfig = {
    maxValue: 5, // Maximum scale value
    
    subscales: {
        precontemplation: {
            label: 'Pré-Contemplação',
            angle: -1.5708, // -π/2 (Top)
            color: 'rgb(239, 68, 68)'
        },
        contemplation: {
            label: 'Contemplação',
            angle: 0, // Right
            color: 'rgb(249, 115, 22)'
        },
        action: {
            label: 'Ação',
            angle: 1.5708, // π/2 (Bottom)
            color: 'rgb(34, 197, 94)'
        },
        maintenance: {
            label: 'Manutenção',
            angle: 3.1416, // π (Left)
            color: 'rgb(139, 92, 246)'  // violet (distinct from Preparação blue)
        }
    },
    
    dataOrder: ['precontemplation', 'contemplation', 'action', 'maintenance']
};
