# app/forms/form1/scoring.py

import json
import plotly.graph_objects as go
from plotly.subplots import make_subplots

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

def generate_bar_chart(score_data):
    """
    Generate a horizontal bar chart showing the readiness level
    
    Args:
        score_data: Dictionary with scoring information from calculate_scores
    
    Returns:
        JSON representation of the Plotly figure
    """
    readiness_score = score_data["readiness_score"]
    
    # Create figure
    fig = go.Figure()
    
    # Add background colored regions for each stage - FULL HEIGHT
    # Pré-Contemplação (red) - 0 to 8
    fig.add_shape(
        type="rect",
        x0=0, x1=8,
        y0=-0.5, y1=1.5,  # Extended to cover the full height including annotations
        fillcolor="rgba(254, 226, 226, 0.5)",  # bg-red-100 with transparency
        line=dict(width=0),
        layer="below"
    )
    
    # Contemplação (yellow) - 8 to 11
    fig.add_shape(
        type="rect",
        x0=8, x1=11,
        y0=-0.5, y1=1.5,  # Extended to cover the full height including annotations
        fillcolor="rgba(254, 249, 195, 0.5)",  # bg-yellow-100 with transparency
        line=dict(width=0),
        layer="below"
    )
    
    # Preparação / Manutenção (blue) - 11 to 14
    fig.add_shape(
        type="rect",
        x0=11, x1=14,
        y0=-0.5, y1=1.5,  # Extended to cover the full height including annotations
        fillcolor="rgba(219, 234, 254, 0.5)",  # bg-blue-100 with transparency
        line=dict(width=0),
        layer="below"
    )
    
    # Create the horizontal bar for the readiness score
    fig.add_trace(go.Bar(
        x=[readiness_score],
        y=["Prontidão  "],
        orientation='h',
        marker=dict(color='royalblue'),
        width=0.6,
    ))
    
    # Add stage indicators - vertical lines
    fig.add_shape(type="line", x0=8, y0=-0.5, x1=8, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
    fig.add_shape(type="line", x0=11, y0=-0.5, x1=11, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
    fig.add_shape(type="line", x0=14, y0=-0.5, x1=14, y1=1.5, line=dict(color="gray", width=1, dash="dash"))
    
    # Add text annotations for the stages
    #fig.add_annotation(x=4, y=1.3, text="Pré-Contemplação", showarrow=False)
    #fig.add_annotation(x=9.5, y=1.3, text="Contemplação", showarrow=False)
    #fig.add_annotation(x=12.5, y=1.3, text="Preparação / Manutenção", showarrow=False)
    
    # Update layout
    fig.update_layout(
        xaxis=dict(
            range=[0, 14],  # Set x-axis range to end at 14
            dtick=1  # Set tick spacing
        ),
        yaxis=dict(
            title="",
            showticklabels=True
        ),
        height=300,
        margin=dict(l=50, r=50, t=80, b=50),
    )
    
    return fig.to_json()
def generate_radar_chart(score_data):
    """
    Generate a radar chart showing the subscale scores
    
    Args:
        score_data: Dictionary with scoring information from calculate_scores
        
    Returns:
        JSON representation of the Plotly figure
    """
    subscale_means = score_data["subscale_means"]
    
    # Define categories for the radar chart
    categories = ["Pré-Contemplação", "Contemplação", "Ação", "Manutenção"]
    values = [
        subscale_means["precontemplation"],
        subscale_means["contemplation"],
        subscale_means["action"],
        subscale_means["maintenance"]
    ]
    
    fig = go.Figure()
    
    # Add radar chart trace
    fig.add_trace(go.Scatterpolar(
        r=values,
        theta=categories,
        fill='toself',
        name='Subscale Scores',
        line_color='royalblue'
    ))
    
    # Update layout
    fig.update_layout(
        polar=dict(
            radialaxis=dict(
                visible=True,
                range=[0, 5]  # Scores range from 1-5
            ),
            # We'll use the default angular axis but add custom annotations
        ),
        showlegend=False,
        height=400,
        margin=dict(l=80, r=80, t=40, b=40)
    )
    
    # Add annotations for better label positioning
    fig.add_annotation(text="Pré-Contemplação", x=0.5, y=1.09, showarrow=False, xref="paper", yref="paper")
    fig.add_annotation(text="Contemplação", x=0.89, y=0.5, showarrow=False, xref="paper", yref="paper")
    fig.add_annotation(text="Ação", x=0.5, y=-0.088, showarrow=False, xref="paper", yref="paper")
    fig.add_annotation(text="Manutenção", x=0.135, y=0.5, showarrow=False, xref="paper", yref="paper")
    
    # Hide the original axis labels
    fig.update_polars(angularaxis_showticklabels=False)
    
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
    bar_chart = generate_bar_chart(score_data)
    radar_chart = generate_radar_chart(score_data)
    
    return {
        "bar_chart": bar_chart,
        "radar_chart": radar_chart,
        "scores": score_data
    }