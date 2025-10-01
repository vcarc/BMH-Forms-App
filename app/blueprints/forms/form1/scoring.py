# app/forms/form1/scoring.py

import json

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

def calculate_scores(responses):
    """
    Calculate subscale scores and readiness score
    
    Args:
        responses: Dictionary with question numbers as keys and response values (1-5) as values
    
    Returns:
        Dictionary with subscale scores, means, and readiness score
    """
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
            q_key = str(q_num)
            if q_key in responses and q_num not in OMIT_QUESTIONS:
                subscale_scores[subscale].append(int(responses[q_key]))
    
    # Calculate means for each subscale
    subscale_means = {}
    for subscale, scores in subscale_scores.items():
        if scores:  # Check if there are any scores for this subscale
            subscale_means[subscale] = sum(scores) / 7  # Divide by 7 as per instructions
        else:
            subscale_means[subscale] = 0
    
    # Calculate readiness score: (C + A + M) - PC
    readiness_score = (
        subscale_means["contemplation"] + 
        subscale_means["action"] + 
        subscale_means["maintenance"] - 
        subscale_means["precontemplation"]
    )
    
    # Determine stage based on readiness score
    if readiness_score <= 8:
        stage = "Pré-Contemplação"
    elif 8 < readiness_score <= 11:
        stage = "Contemplação"
    elif 11 < readiness_score <= 14:
        stage = "Preparação / Manutenção"
    else:
        stage = "Ação"
    
    return {
        "subscale_scores": subscale_scores,
        "subscale_means": subscale_means,
        "readiness_score": readiness_score,
        "stage": stage
    }


def process_responses(responses):
    """
    Process the form responses to generate scores
    
    Args:
        responses: Dictionary with question IDs and their corresponding answers
    
    Returns:
        Dictionary with score information
    """
    # Calculate scores
    score_data = calculate_scores(responses)
    
    return {
        "scores": score_data
    }