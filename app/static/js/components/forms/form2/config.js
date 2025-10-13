// Form2 (Roda da Saúde) Gauge Chart Configuration
export const form2GaugeConfig = {
    maxScore: 90, // 6 categories * 15 points max
    showScoreLabel: true, // Show "de 90" text below score
    
    levels: [
        {
            range: [18, 32],
            color: 'rgb(239, 68, 68)', // Red
            label: '18-32 pontos',
            description: 'Pontuação muito baixa - precisa de atenção urgente'
        },
        {
            range: [33, 47],
            color: 'rgb(249, 115, 22)', // Orange
            label: '33-47 pontos',
            description: 'É a hora de buscar suporte para ajudar a desenvolver hábitos saudáveis.'
        },
        {
            range: [48, 62],
            color: 'rgb(234, 179, 8)', // Yellow
            label: '48-62 pontos',
            description: 'Nada mal, mas, o suporte poderia ajudá-lo a viver em seu potencial máximo.'
        },
        {
            range: [63, 76],
            color: 'rgb(59, 130, 246)', // Blue
            label: '63-76 pontos',
            description: 'Pontuação boa - está no caminho certo'
        },
        {
            range: [77, 90],
            color: 'rgb(16, 185, 129)', // Green
            label: '77-90 pontos',
            description: 'Pontuação excelente - muito bem!'
        }
    ]
};

// Form2 Category Bar Chart Configuration
export const form2CategoryConfig = {
    maxScore: 15, // Maximum score per category
    
    categories: {
        ambiente_fisico: {
            label: 'Ambiente Físico',
            color: 'rgb(239, 68, 68)',
            description: 'Segurança, organização e contato com a natureza'
        },
        nutricao_estilo_vida: {
            label: 'Nutrição & Estilo de Vida',
            color: 'rgb(249, 115, 22)',
            description: 'Alimentação equilibrada, peso saudável e energia no dia a dia'
        },
        bem_estar_mental_emocional: {
            label: 'Bem-Estar Mental & Emocional',
            color: 'rgb(234, 179, 8)',
            description: 'Humor, equilíbrio e como você lida com o estresse'
        },
        realizacao_proposito: {
            label: 'Realização e Propósito',
            color: 'rgb(59, 130, 246)',
            description: 'Sentido de vida, metas claras e apoio das pessoas próximas'
        },
        atividade_fisica_fitness: {
            label: 'Atividade Física e Fitness',
            color: 'rgb(16, 185, 129)',
            description: 'Exercício, disposição e satisfação com o corpo'
        },
        sono_repouso: {
            label: 'Sono e Repouso',
            color: 'rgb(139, 92, 246)',
            description: 'Dormir bem, descansar e recuperar as energias'
        }
    },
    
    dataOrder: [
        'ambiente_fisico',
        'nutricao_estilo_vida',
        'bem_estar_mental_emocional',
        'realizacao_proposito',
        'atividade_fisica_fitness',
        'sono_repouso'
    ]
};