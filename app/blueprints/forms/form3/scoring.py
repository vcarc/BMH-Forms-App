# app/forms/form3/scoring.py

import json

def process_responses(form_data):
    """
    Process responses for the Rastreamento Metabólico form.
    
    Args:
        form_data: Dictionary with question_id: answer pairs
    
    Returns:
        Dictionary with processed data and scores
    """
    # Convert both keys and values to integers
    answers = {int(k): int(v) for k, v in form_data.items()}
    
    # Validate all answers are within valid range (0-4)
    for question_id, answer in answers.items():
        if answer < 0 or answer > 4:
            print(f"Warning: Invalid answer {answer} for question {question_id}, defaulting to 0")
            answers[question_id] = 0
    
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
    total_questions = 66  # Total number of questions in the form
    
    for segment, question_indices in segments.items():
        segment_total = sum(answers.get(q, 0) for q in question_indices)
        segment_questions = len(question_indices)  # Number of questions in this segment
        max_segment_score = segment_questions * 4  # Maximum possible score for this segment (4 per question)
        segment_scores[segment] = {
            "raw_score": segment_total,
            "max_possible": max_segment_score,
            "percentage": round(segment_total / total_score * 100, 2) if total_score > 0 else 0,  # Percentage of segment points relative to total score
            "distribuicao": round(segment_total / total_score * 100, 2) if total_score > 0 else 0  # Percentage of segment points relative to total score
        }
    
    max_possible_score = len(answers) * 4  # Maximum possible score (4 per question)
    
    # Define all levels for gauge display and animation
    all_levels = [
        {
            "name": "Muito Baixo",
            "range": (0, 19),
            "color": "#4CAF50",  # Green - tabela de pontos color
            "badge_class": "bg-green-100 text-green-800",
            "description": "Pessoas mais saudáveis, com menor chance de terem hipersensibilidades"
        },
        {
            "name": "Baixo",
            "range": (20, 30),
            "color": "#FF9800",  # Orange - tabela de pontos color
            "badge_class": "bg-orange-100 text-orange-800",
            "description": "Indicativo de existência de hipersensibilidades"
        },
        {
            "name": "Alto",
            "range": (31, 100),
            "color": "#F44336",  # Red - tabela de pontos color
            "badge_class": "bg-red-100 text-red-800",
            "description": "Absoluta certeza da existência de hipersensibilidade"
        },
        {
            "name": "Muito Alto",
            "range": (101, 264),
            "color": "#9C27B0",  # Purple - tabela de pontos color
            "badge_class": "bg-purple-100 text-purple-800",
            "description": "Pode estar associado à presença de outras doenças crônicas e degenerativas"
        }
    ]
    
    # Calculate which level this score belongs to
    current_level = None
    for level in all_levels:
        min_score, max_score = level["range"]
        if min_score <= total_score <= max_score:
            current_level = level
            break
    
    # Fallback to first level if no match
    if current_level is None:
        current_level = all_levels[0]
    
    # Calculate symptoms by score (0-4 points)
    symptoms_by_score = {}
    from app.blueprints.forms.form3.questions import QUESTIONS, CATEGORIES
    
    # Initialize all score levels
    for score in range(5):  # 0, 1, 2, 3, 4
        symptoms_by_score[score] = []
    
    # Process all questions (1-66)
    for question_id in range(1, 67):  # Questions are 1-indexed
        answer = answers.get(question_id, 0)  # Default to 0 if not answered
        
        # Validate answer is within valid range (0-4)
        if answer < 0 or answer > 4:
            print(f"Warning: Invalid answer {answer} for question {question_id}, defaulting to 0")
            answer = 0
        
        if question_id <= len(QUESTIONS):
            question = QUESTIONS[question_id - 1]
            symptoms_by_score[answer].append({
                "question_id": question_id,
                "text": question["text"],
                "category": question["category"],
                "score": answer
            })
    
    # Only include score levels that have symptoms
    high_scoring_symptoms = {score: symptoms for score, symptoms in symptoms_by_score.items() if symptoms}
    
    # Prepare the result data
    result = {
        "scores": {
            "total_score": total_score,
            "max_possible": max_possible_score,
            "current_level": current_level,
            "all_levels": all_levels,
            "segment_scores": segment_scores,
            "high_scoring_symptoms": high_scoring_symptoms
        }
    }
    
    return result
