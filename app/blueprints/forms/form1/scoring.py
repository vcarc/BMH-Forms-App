# app/forms/form1/scoring.py

import json
import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

# Mapping of questions to subscales based on the URICA 32-item image
QUESTION_MAPPING = {
    # Precontemplation questions
    "precontemplation": [1, 5, 11, 13, 23, 26, 29, 31],
    # Contemplation questions
    "contemplation": [2, 4, 8, 12, 15, 19, 21, 24],
    # Action questions
    "action": [3, 7, 10, 14, 17, 20, 25, 30],
    # Maintenance questions
    "maintenance": [6, 9, 16, 18, 22, 27, 28, 32]
}

# Questions marked with "omit" which should be excluded from scoring
OMIT_QUESTIONS = [4, 9, 20, 31]

def calculate_scores(form_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Calculate subscale scores and readiness score
    
    Args:
        form_data: Dictionary with question numbers as keys and response values (1-5) as values
    
    Returns:
        Dictionary with subscale scores, means, and readiness score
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
    # Initialize scores for each subscale
    subscale_scores = {
        "precontemplation": [],
        "contemplation": [],
        "action": [],
        "maintenance": []
    }
    
    # Assign responses to their respective subscales, excluding omitted questions
    for subscale, questions in QUESTION_MAPPING.items():
        for q_num in questions:
            if q_num in answers and q_num not in OMIT_QUESTIONS:
                subscale_scores[subscale].append(answers[q_num])
    
    # Calculate means for each subscale
    subscale_means = {}
    for subscale, scores in subscale_scores.items():
        if scores:  # Check if there are any scores for this subscale
            subscale_means[subscale] = sum(scores) / 7  # Divide by 7 as per instructions
        else:
            subscale_means[subscale] = 0
    
    # Calculate readiness score: (C + A + M) - PC
    # Apply floor value of 0 (minimum possible score is 0, not negative)
    # Round to 2 decimals: each mean is computed as an independent float division,
    # so a true value of e.g. 11.0 can surface as 11.000000000000002. Without
    # rounding, such a value falls into the 0.01-wide gaps between stage ranges
    # (e.g. between 11 and 11.01) and silently defaults to the first stage.
    readiness_score = round(max(0.0, (
        subscale_means["contemplation"] + 
        subscale_means["action"] + 
        subscale_means["maintenance"] - 
        subscale_means["precontemplation"]
    )), 2)
    
    # Define all stages with their styling information
    all_stages = [
        {
            "name": "Pré-Contemplação",
            "range": (float('-inf'), 7.99),
            "color": "rgb(239, 68, 68)",  # Red - tabela de pontos color
            "badge_class": "stage-precontemplation",
            "text_color": "text-red-500"
        },
        {
            "name": "Contemplação", 
            "range": (8, 10.99),
            "color": "rgb(249, 115, 22)",  # Orange - tabela de pontos color
            "badge_class": "stage-contemplation",
            "text_color": "text-orange-500"
        },
        {
            "name": "Preparação",
            "range": (11, 13.99),
            "color": "rgb(59, 130, 246)",  # Blue - tabela de pontos color
            "badge_class": "stage-preparation", 
            "text_color": "text-blue-500"
        },
        {
            "name": "Ação",
            "range": (14, 14),
            "color": "rgb(34, 197, 94)",  # Green - tabela de pontos color
            "badge_class": "stage-action",
            "text_color": "text-green-500"
        }
    ]
    
    # Determine current stage based on readiness score
    current_stage = None
    for stage in all_stages:
        min_score, max_score = stage["range"]
        if min_score <= readiness_score <= max_score:
            current_stage = stage
            break
    
    # Fallback to first stage if no match. This should be unreachable now that the
    # score is rounded to 2 decimals (no value can land inside the range gaps), so
    # reaching here signals a range misconfiguration worth surfacing.
    if current_stage is None:
        logger.warning(
            f"Readiness score {readiness_score} matched no stage range; "
            f"defaulting to '{all_stages[0]['name']}'"
        )
        current_stage = all_stages[0]
    
    return {
        "subscale_scores": subscale_scores,
        "subscale_means": subscale_means,
        "readiness_score": readiness_score,
        "stage": current_stage,
        "all_stages": all_stages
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