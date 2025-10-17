# app/forms/form2/scoring.py

import json
import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

# Mapping of questions to categories
CATEGORY_MAPPING = {
    "ambiente_fisico": [1, 2, 3],  # Questions 1-3
    "nutricao_estilo_vida": [4, 5, 6],  # Questions 4-6
    "bem_estar_mental_emocional": [7, 8, 9],  # Questions 7-9
    "realizacao_proposito": [10, 11, 12],  # Questions 10-12
    "atividade_fisica_fitness": [13, 14, 15],  # Questions 13-15
    "sono_repouso": [16, 17, 18]  # Questions 16-18
}

# Category names for display
CATEGORY_NAMES = {
    "ambiente_fisico": "Ambiente Físico",
    "nutricao_estilo_vida": "Nutrição & Estilo de Vida",
    "bem_estar_mental_emocional": "Bem-Estar Mental & Emocional",
    "realizacao_proposito": "Realização e Propósito",
    "atividade_fisica_fitness": "Atividade Física e Fitness",
    "sono_repouso": "Sono e Repouso"
}

def calculate_scores(form_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Calculate category scores and total score
    
    Args:
        form_data: Dictionary with question numbers as keys and response values (1-5) as values
    
    Returns:
        Dictionary with category scores and total score
    """
    # Validate input data
    if not form_data:
        logger.error("Form data cannot be empty")
        raise ValueError("Form data cannot be empty")
    
    # Convert and validate answers
    answers = {}
    for q_id, answer in form_data.items():
        try:
            answer_int = int(answer)
            if answer_int < 1 or answer_int > 5:
                logger.warning(f"Invalid answer {answer} for question {q_id}, expected 1-5")
                continue
            answers[int(q_id)] = answer_int
        except (ValueError, TypeError):
            logger.warning(f"Invalid answer {answer} for question {q_id}, skipping")
            continue
    # Initialize scores for each category
    category_scores = {
        "ambiente_fisico": 0,
        "nutricao_estilo_vida": 0,
        "bem_estar_mental_emocional": 0,
        "realizacao_proposito": 0,
        "atividade_fisica_fitness": 0,
        "sono_repouso": 0
    }
    
    # Calculate category scores
    for category, questions in CATEGORY_MAPPING.items():
        total = 0
        for q_num in questions:
            if q_num in answers:
                total += answers[q_num]
        category_scores[category] = total
    
    # Calculate total score (sum of all responses)
    total_score = sum(category_scores.values())
    
    # Define all levels with their styling information
    all_levels = [
        {
            "name": "Muito Baixo",
            "range": [18, 32],
            "color": "rgb(239, 68, 68)",  # Red - tabela de pontos color
            "label": "18-32 pontos",
            "badge_class": "bg-red-100 text-red-500",
            "description": "Pontuação muito baixa - precisa de atenção urgente"
        },
        {
            "name": "Baixo",
            "range": [33, 47],
            "color": "rgb(249, 115, 22)",  # Orange - tabela de pontos color
            "label": "33-47 pontos",
            "badge_class": "bg-orange-100 text-orange-500",
            "description": "Pontuação baixa - precisa de melhorias"
        },
        {
            "name": "Médio",
            "range": [48, 62],
            "color": "rgb(234, 179, 8)",  # Yellow - tabela de pontos color
            "label": "48-62 pontos",
            "badge_class": "bg-yellow-100 text-yellow-500",
            "description": "Pontuação média - pode melhorar"
        },
        {
            "name": "Bom",
            "range": [63, 76],
            "color": "rgb(59, 130, 246)",  # Blue - tabela de pontos color
            "label": "63-76 pontos",
            "badge_class": "bg-blue-100 text-blue-500",
            "description": "Pontuação boa - está no caminho certo"
        },
        {
            "name": "Excelente",
            "range": [77, 90],
            "color": "rgb(16, 185, 129)",  # Green - tabela de pontos color
            "label": "77-90 pontos",
            "badge_class": "bg-green-100 text-green-500",
            "description": "Pontuação excelente - muito bem!"
        }
    ]
    
    # Determine current level based on total score
    current_level = None
    for level in all_levels:
        min_score, max_score = level["range"]
        if min_score <= total_score <= max_score:
            current_level = level
            break
    
    # Fallback to first level if no match
    if current_level is None:
        current_level = all_levels[0]
    
    return {
        "category_scores": category_scores,
        "total_score": total_score,
        "current_level": current_level,
        "all_levels": all_levels
    }


def process_responses(form_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Process form responses and return scoring data.
    
    Args:
        form_data: Dictionary of form responses
        
    Returns:
        Dictionary containing scores data
    """
    # Calculate scores using the main scoring function
    score_data = calculate_scores(form_data)
    
    # Return only scores data - chart configuration is handled in frontend
    return {
        "scores": score_data
    }