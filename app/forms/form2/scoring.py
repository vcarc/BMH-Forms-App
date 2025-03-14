# app/forms/form2/scoring.py

import json

# Define environmental group
ENVIRONMENTAL = [0, 1, 2]  # Questions 1-3

# Define nutrition group
NUTRITION = [3, 4, 5]  # Questions 4-6

# Define emotional group
EMOTIONAL = [6, 7, 8]  # Questions 7-9

# Define identity group
IDENTITY = [9, 10, 11]  # Questions 10-12

# Define physical group
PHYSICAL = [12, 13, 14]  # Questions 13-15

# Define sleep group
SLEEP = [15, 16, 17]  # Questions 16-18

# Map each question to its category
QUESTION_MAPPING = {
    "environmental": ENVIRONMENTAL,
    "nutrition": NUTRITION,
    "emotional": EMOTIONAL,
    "identity": IDENTITY,
    "physical": PHYSICAL,
    "sleep": SLEEP
}

def process_responses(responses):
    """
    Process the responses and calculate scores for each category.
    Returns visualization data and scores.
    """
    # Convert responses to integers if they're stored as strings
    numerical_responses = {}
    for q_num, answer in responses.items():
        numerical_responses[int(q_num)] = int(answer)
    
    # Calculate scores for each category
    category_scores = {}
    
    for category, questions in QUESTION_MAPPING.items():
        # Get answers for this category's questions
        category_answers = [numerical_responses.get(q+1, 0) for q in questions]  # +1 because questions are 1-indexed
        
        # Calculate mean score for this category
        if category_answers:
            category_mean = sum(category_answers) / len(category_answers)
            category_scores[category] = round(category_mean, 2)
        else:
            category_scores[category] = 0
    
    # Calculate overall wellness score (average of all category means)
    overall_score = sum(category_scores.values()) / len(category_scores) if category_scores else 0
    
    # Prepare radar chart data
    radar_chart_data = {
        "labels": ["Ambiente", "Nutrição", "Emocional", "Identidade", "Físico", "Sono"],
        "datasets": [{
            "label": "Pontuação",
            "data": [
                category_scores.get("environmental", 0),
                category_scores.get("nutrition", 0),
                category_scores.get("emotional", 0),
                category_scores.get("identity", 0),
                category_scores.get("physical", 0),
                category_scores.get("sleep", 0)
            ],
            "fill": True,
            "backgroundColor": "rgba(238, 230, 81, 0.2)",
            "borderColor": "rgb(238, 230, 81)",
            "pointBackgroundColor": "rgb(238, 230, 81)",
            "pointBorderColor": "#fff",
            "pointHoverBackgroundColor": "#fff",
            "pointHoverBorderColor": "rgb(238, 230, 81)"
        }]
    }
    
    # Prepare bar chart data for a simple representation
    bar_chart_data = {
        "labels": ["Ambiente", "Nutrição", "Emocional", "Identidade", "Físico", "Sono", "Total"],
        "datasets": [{
            "label": "Pontuação",
            "data": [
                category_scores.get("environmental", 0),
                category_scores.get("nutrition", 0),
                category_scores.get("emotional", 0),
                category_scores.get("identity", 0),
                category_scores.get("physical", 0),
                category_scores.get("sleep", 0),
                overall_score
            ],
            "backgroundColor": [
                "rgba(255, 99, 132, 0.5)",
                "rgba(54, 162, 235, 0.5)",
                "rgba(255, 206, 86, 0.5)",
                "rgba(75, 192, 192, 0.5)",
                "rgba(153, 102, 255, 0.5)",
                "rgba(255, 159, 64, 0.5)",
                "rgba(238, 230, 81, 0.7)"
            ]
        }]
    }
    
    # Prepare the result data
    result_data = {
        "scores": {
            "category_scores": category_scores,
            "overall_score": round(overall_score, 2)
        },
        "radar_chart": json.dumps(radar_chart_data),
        "bar_chart": json.dumps(bar_chart_data)
    }
    
    return result_data