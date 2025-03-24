# app/forms/form2/scoring.py

import json
import plotly.graph_objects as go
from plotly.subplots import make_subplots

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

def calculate_scores(responses):
    """
    Calculate category scores and total score
    
    Args:
        responses: Dictionary with question numbers as keys and response values (1-5) as values
    
    Returns:
        Dictionary with category scores and total score
    """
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
            q_key = str(q_num)
            if q_key in responses:
                total += int(responses[q_key])
        category_scores[category] = total
    
    # Calculate total score (sum of all responses)
    total_score = sum(category_scores.values())
    
    return {
        "category_scores": category_scores,
        "total_score": total_score
    }

def generate_category_chart(score_data):
    """
    Generate a horizontal bar chart showing the category scores
    
    Args:
        score_data: Dictionary with scoring information from calculate_scores
    
    Returns:
        JSON representation of the Plotly figure
    """
    category_scores = score_data["category_scores"]
    
    # Create categories and values lists for the chart
    categories = []
    values = []
    
    # Order categories for display
    ordered_categories = [
        "ambiente_fisico",
        "nutricao_estilo_vida", 
        "bem_estar_mental_emocional",
        "realizacao_proposito",
        "atividade_fisica_fitness",
        "sono_repouso"
    ]
    
    for category in ordered_categories:
        categories.append(CATEGORY_NAMES[category])
        values.append(category_scores[category])
    
    # Create figure
    fig = go.Figure()
    
    # Add bar chart
    fig.add_trace(go.Bar(
        x=values,
        y=categories,
        orientation='h',
        marker=dict(
            color='#eee651',  # Using primary color from form
            line=dict(color='#e8da2d', width=1)
        )
    ))
    
    # Update layout
    fig.update_layout(
        xaxis=dict(
            range=[0, 15],  # Set x-axis range to maximum possible (3 questions * 5 points)
            dtick=3,  # Tick every 3 points
            title="Pontuação (máximo 15 por categoria)"
        ),
        yaxis=dict(
            title="",
            autorange="reversed"  # To display categories from top to bottom
        ),
        height=400,
        margin=dict(l=20, r=20, t=30, b=50),
        title="Roda da Saúde - Categorias"
    )
    
    return fig.to_json()

def generate_gauge_chart(score_data):
    """
    Generate a gauge chart showing the total score
    
    Args:
        score_data: Dictionary with scoring information from calculate_scores
    
    Returns:
        JSON representation of the Plotly figure
    """
    total_score = score_data["total_score"]
    max_score = 90  # 18 questions * 5 points
    
    # Create gauge chart
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=total_score,
        domain={'x': [0, 1], 'y': [0, 1]},
        title={'text': "Pontuação Total", 'font': {'size': 24}},
        gauge={
            'axis': {'range': [0, max_score], 'tickwidth': 1},
            'bar': {'color': "#eee651"},  # Using primary color from form
            'bgcolor': "white",
            'borderwidth': 2,
            'bordercolor': "gray",
            'steps': [
                {'range': [0, 30], 'color': '#ffcccc'},
                {'range': [30, 60], 'color': '#ffffcc'},
                {'range': [60, 90], 'color': '#ccffcc'},
            ],
            'threshold': {
                'line': {'color': "red", 'width': 4},
                'thickness': 0.75,
                'value': total_score
            }
        }
    ))
    
    # Update layout
    fig.update_layout(
        height=300,
        margin=dict(l=20, r=20, t=50, b=20),
    )
    
    return fig.to_json()

def process_responses(responses):
    """
    Process the form responses to generate scores and graphs
    
    Args:
        responses: Dictionary with question IDs and their corresponding answers
    
    Returns:
        Dictionary with graph data and score information
    """
    # Calculate scores
    score_data = calculate_scores(responses)
    
    # Generate graphs
    category_chart = generate_category_chart(score_data)
    gauge_chart = generate_gauge_chart(score_data)
    
    return {
        "category_chart": category_chart,
        "gauge_chart": gauge_chart,
        "scores": score_data
    }