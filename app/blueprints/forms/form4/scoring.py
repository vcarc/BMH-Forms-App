# app/forms/form4/scoring.py

import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

def calculate_scores(form_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Calculate DASS-21 subscale scores and severity levels
    
    Args:
        form_data: Dictionary with question_id: answer pairs
    
    Returns:
        Dictionary with calculated scores and levels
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
            if answer_int < 0 or answer_int > 3:
                logger.warning(f"Invalid answer {answer} for question {q_id}, expected 0-3")
                continue
            answers[int(q_id)] = answer_int
        except (ValueError, TypeError):
            logger.warning(f"Invalid answer {answer} for question {q_id}, skipping")
            continue
    
    # DASS-21 subscale mapping
    # Each question maps to either Depression, Anxiety, or Stress
    subscales = {
        "depression": [3, 5, 10, 13, 16, 17, 21],  # Questions 3, 5, 10, 13, 16, 17, 21
        "anxiety": [2, 4, 7, 9, 15, 19, 20],       # Questions 2, 4, 7, 9, 15, 19, 20
        "stress": [1, 6, 8, 11, 12, 14, 18]        # Questions 1, 6, 8, 11, 12, 14, 18
    }
    
    # Calculate subscale scores
    subscale_scores = {}
    for subscale, question_indices in subscales.items():
        # Sum the scores for this subscale
        score = sum(answers.get(q, 0) for q in question_indices)
        
        # DASS-21 multiply by 2 to get comparable scores to the full DASS
        score = score * 2
        
        # Calculate severity level for this subscale
        severity = calculate_severity(subscale, score)
        
        subscale_scores[subscale] = {
            "score": score,
            "severity": severity
        }
    
    # Calculate total score
    total_score = sum(subscale["score"] for subscale in subscale_scores.values())
    
    # Shared DASS-21 severity levels for the unified table
    shared_levels = [
        {
            "range": [0, 9],
            "color": "#4CAF50",  # Green - Normal
            "label": "Normal",
            "description": "Nível normal"
        },
        {
            "range": [10, 12],
            "color": "#8BC34A",  # Light Green - Mild
            "label": "Leve",
            "description": "Nível leve"
        },
        {
            "range": [13, 20],
            "color": "#FF9800",  # Orange - Moderate
            "label": "Moderado",
            "description": "Nível moderado"
        },
        {
            "range": [21, 27],
            "color": "#F44336",  # Red - Severe
            "label": "Severo",
            "description": "Nível severo"
        },
        {
            "range": [28, 42],
            "color": "#9C27B0",  # Purple - Extremely Severe
            "label": "Extremamente Severo",
            "description": "Nível extremamente severo"
        }
    ]
    
    return {
        "total_score": total_score,
        "subscales": subscale_scores,
        "shared_levels": shared_levels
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

def calculate_severity(subscale: str, score: int) -> str:
    """
    Calculate the severity label for a given subscale and score.
    
    Args:
        subscale: String, either "depression", "anxiety", or "stress"
        score: Integer score (after multiplication by 2)
    
    Returns:
        String representing severity level
    """
    # Severity thresholds based on the correct DASS-21 interpretation
    # After multiplication by 2, the ranges are:
    severity_thresholds = {
        "depression": {
            "normal": score <= 9,        # 0-9 = normal
            "mild": 10 <= score <= 12,   # 10-12 = leve
            "moderate": 13 <= score <= 20, # 13-20 = moderada
            "severe": 21 <= score <= 27,  # 21-27 = severo (note: typo in original says 21-17, should be 21-27)
            "extremely_severe": score >= 28 # 28-42 = extremamente severo
        },
        "anxiety": {
            "normal": score <= 6,        # 0-6 = normal
            "mild": 7 <= score <= 9,     # 7-9 = leve
            "moderate": 10 <= score <= 14, # 10-14 = moderado
            "severe": 15 <= score <= 19,  # 15-19 = severo
            "extremely_severe": score >= 20 # 20-42 = extremamente severo
        },
        "stress": {
            "normal": score <= 10,       # 0-10 = normal
            "mild": 11 <= score <= 18,   # 11-18 = leve
            "moderate": 19 <= score <= 26, # 19-26 = moderado
            "severe": 27 <= score <= 34,  # 27-34 = severo
            "extremely_severe": score >= 35 # 35-42 = extremamente severo
        }
    }
    
    # Determine the severity level
    thresholds = severity_thresholds.get(subscale, {})
    severity = next((level for level, condition in thresholds.items() if condition), "normal")
    
    return severity



