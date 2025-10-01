# app/forms/form3/scoring.py

def process_responses(form_data):
    """
    Process responses for the Rastreamento Metabólico form.
    
    Args:
        form_data: Dictionary with question_id: answer pairs
    
    Returns:
        Dictionary with processed data and scores
    """
    # Convert values to integers (keys are already integers from services.py)
    answers = {k: int(v) for k, v in form_data.items()}
    
    # Calculate the total score (sum of all responses)
    total_score = sum(answers.values())
    
    # Calculate segment scores
    segments = {
        "cabeça": [1, 2, 3, 4],
        "olhos": [5, 6, 7, 8],
        "ouvidos": [9, 10, 11, 12],
        "nariz": [13, 14, 15, 16, 17],
        "boca_garganta": [18, 19, 20, 21, 22],
        "pele": [23, 24, 25, 26, 27],
        "coração": [28, 29, 30],
        "pulmões": [31, 32, 33, 34],
        "trato_digestivo": [35, 36, 37, 38, 39, 40, 41],
        "articulações_músculos": [42, 43, 44, 45, 46],
        "energia_atividade": [47, 48, 49, 50],
        "mente": [51, 52, 53, 54, 55, 56, 57, 58],
        "emoções": [59, 60, 61, 62],
        "outros": [63, 64, 65, 66]
    }
    
    segment_scores = {}
    for segment, question_indices in segments.items():
        segment_total = sum(answers.get(q, 0) for q in question_indices)
        segment_max = len(question_indices) * 4  # Maximum possible score (4 per question)
        segment_scores[segment] = {
            "raw_score": segment_total,
            "percentage": round(segment_total / segment_max * 100, 1)
        }
    
    # Calculate severity level based on total score
    max_possible_score = len(answers) * 4  # Maximum possible score (4 per question)
    percentage_score = (total_score / max_possible_score) * 100
    
    severity_levels = {
        "baixa": percentage_score < 25,
        "moderada": 25 <= percentage_score < 50,
        "alta": 50 <= percentage_score < 75,
        "muito_alta": percentage_score >= 75
    }
    
    # Determine the severity level
    severity = next((level for level, condition in severity_levels.items() if condition), "baixa")
    
    # Prepare the result data
    result = {
        "scores": {
            "total_score": total_score,
            "max_possible": max_possible_score,
            "percentage": round(percentage_score, 1),
            "severity": severity,
            "segment_scores": segment_scores
        }
    }
    
    return result
