"""Synthetic dashboard score profiles; no database access at import time.

Run with python -m tests.fixtures.dashboard.create_form3_stage_tests
inside the configured local development environment.
"""

from tests.fixtures.dashboard.seed import run_cli

LEVELS = ('Muito Baixo', 'Baixo', 'Alto', 'Muito Alto')

def create_form3_test_data(level_name):
    """Create test form data for specific scoring level"""
    
    if level_name == "Muito Baixo":
        # Target score: 0-19 points (mostly 0s with some 1s)
        form_data = {}
        for i in range(1, 67):  # 66 questions
            if i <= 15:  # First 15 questions get 1 point
                form_data[str(i)] = "1"
            else:  # Rest get 0 points
                form_data[str(i)] = "0"
        return form_data
    
    elif level_name == "Baixo":
        # Target score: 20-30 points (mostly 1s with some 2s)
        form_data = {}
        for i in range(1, 67):  # 66 questions
            if i <= 5:  # First 5 questions get 2 points
                form_data[str(i)] = "2"
            elif i <= 25:  # Next 20 questions get 1 point
                form_data[str(i)] = "1"
            else:  # Rest get 0 points
                form_data[str(i)] = "0"
        return form_data
    
    elif level_name == "Alto":
        # Target score: 31-100 points (mix of 2s, 3s, and 4s)
        form_data = {}
        for i in range(1, 67):  # 66 questions
            if i <= 5:  # First 5 questions get 4 points
                form_data[str(i)] = "4"
            elif i <= 15:  # Next 10 questions get 3 points
                form_data[str(i)] = "3"
            elif i <= 30:  # Next 15 questions get 2 points
                form_data[str(i)] = "2"
            elif i <= 45:  # Next 15 questions get 1 point
                form_data[str(i)] = "1"
            else:  # Rest get 0 points
                form_data[str(i)] = "0"
        return form_data
    
    elif level_name == "Muito Alto":
        # Target score: 101-264 points (mostly 3s and 4s)
        form_data = {}
        for i in range(1, 67):  # 66 questions
            if i <= 20:  # First 20 questions get 4 points
                form_data[str(i)] = "4"
            elif i <= 40:  # Next 20 questions get 3 points
                form_data[str(i)] = "3"
            elif i <= 55:  # Next 15 questions get 2 points
                form_data[str(i)] = "2"
            else:  # Rest get 1 point
                form_data[str(i)] = "1"
        return form_data


def profiles():
    return [(level, create_form3_test_data(level)) for level in LEVELS]


if __name__ == '__main__':
    run_cli('form3')
