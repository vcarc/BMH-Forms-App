# app/forms/form4/scoring.py

def process_responses(form_data):
    """
    Process responses for the DASS-21 form.
    
    Args:
        form_data: Dictionary with question_id: answer pairs
    
    Returns:
        Dictionary with processed data and scores
    """
    # Convert values to integers (keys are already integers from services.py)
    answers = {k: int(v) for k, v in form_data.items()}
    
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
    
    # Prepare the result data
    result = {
        "scores": {
            "total_score": total_score,
            "subscales": subscale_scores
        }
    }
    
    return result

def calculate_severity(subscale, score):
    """
    Calculate the severity label for a given subscale and score.
    
    Args:
        subscale: String, either "depression", "anxiety", or "stress"
        score: Integer score (after multiplication by 2)
    
    Returns:
        String representing severity level
    """
    # Severity thresholds based on the DASS Manual
    severity_thresholds = {
        "depression": {
            "normal": score <= 9,
            "mild": 10 <= score <= 13,
            "moderate": 14 <= score <= 20,
            "severe": 21 <= score <= 27,
            "extremely_severe": score >= 28
        },
        "anxiety": {
            "normal": score <= 7,
            "mild": 8 <= score <= 9,
            "moderate": 10 <= score <= 14,
            "severe": 15 <= score <= 19,
            "extremely_severe": score >= 20
        },
        "stress": {
            "normal": score <= 14,
            "mild": 15 <= score <= 18,
            "moderate": 19 <= score <= 25,
            "severe": 26 <= score <= 33,
            "extremely_severe": score >= 34
        }
    }
    
    # Determine the severity level
    thresholds = severity_thresholds.get(subscale, {})
    severity = next((level for level, condition in thresholds.items() if condition), "normal")
    
    return severity

