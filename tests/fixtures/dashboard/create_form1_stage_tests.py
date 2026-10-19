"""Synthetic dashboard score profiles; no database access at import time.

Run with python -m tests.fixtures.dashboard.create_form1_stage_tests
inside the configured local development environment.
"""

from tests.fixtures.dashboard.seed import run_cli

LEVELS = ('Pré-Contemplação', 'Contemplação', 'Preparação', 'Ação')

def create_stage_test_data(stage_name):
    """Create test form data for specific stage"""
    
    if stage_name == "Pré-Contemplação":
        # Low readiness score: High PC, Low C, A, M (target: 0-8)
        return {
            "1": "4",   # Precontemplation - high score
            "2": "2",   # Contemplation - low score
            "3": "2",   # Action - low score
            "4": "3",   # Omitted question
            "5": "4",   # Precontemplation - high score
            "6": "2",   # Maintenance - low score
            "7": "2",   # Action - low score
            "8": "2",   # Contemplation - low score
            "9": "3",   # Omitted question
            "10": "2",  # Action - low score
            "11": "4",  # Precontemplation - high score
            "12": "2",  # Contemplation - low score
            "13": "4",  # Precontemplation - high score
            "14": "2",  # Action - low score
            "15": "2",  # Contemplation - low score
            "16": "2",  # Maintenance - low score
            "17": "2",  # Action - low score
            "18": "2",  # Maintenance - low score
            "19": "2",  # Contemplation - low score
            "20": "3",  # Omitted question
            "21": "2",  # Contemplation - low score
            "22": "2",  # Maintenance - low score
            "23": "4",  # Precontemplation - high score
            "24": "2",  # Contemplation - low score
            "25": "2",  # Action - low score
            "26": "4",  # Precontemplation - high score
            "27": "2",  # Maintenance - low score
            "28": "2",  # Maintenance - low score
            "29": "4",  # Precontemplation - high score
            "30": "2",  # Action - low score
            "31": "3",  # Omitted question
            "32": "2"   # Maintenance - low score
        }
    
    elif stage_name == "Contemplação":
        # Medium readiness score: Low PC, Medium C, A, M (target: 8.01-11)
        return {
            "1": "2",   # Precontemplation - low score
            "2": "4",   # Contemplation - high score
            "3": "4",   # Action - high score
            "4": "3",   # Omitted question
            "5": "2",   # Precontemplation - low score
            "6": "4",   # Maintenance - high score
            "7": "4",   # Action - high score
            "8": "4",   # Contemplation - high score
            "9": "3",   # Omitted question
            "10": "4",  # Action - high score
            "11": "2",  # Precontemplation - low score
            "12": "4",  # Contemplation - high score
            "13": "2",  # Precontemplation - low score
            "14": "4",  # Action - high score
            "15": "4",  # Contemplation - high score
            "16": "4",  # Maintenance - high score
            "17": "4",  # Action - high score
            "18": "4",  # Maintenance - high score
            "19": "4",  # Contemplation - high score
            "20": "3",  # Omitted question
            "21": "4",  # Contemplation - high score
            "22": "4",  # Maintenance - high score
            "23": "2",  # Precontemplation - low score
            "24": "4",  # Contemplation - high score
            "25": "4",  # Action - high score
            "26": "2",  # Precontemplation - low score
            "27": "4",  # Maintenance - high score
            "28": "4",  # Maintenance - high score
            "29": "2",  # Precontemplation - low score
            "30": "4",  # Action - high score
            "31": "3",  # Omitted question
            "32": "4"   # Maintenance - high score
        }
    
    elif stage_name == "Preparação":
        # High readiness score: Low PC, High C, A, M
        return {
            "1": "2",   # Precontemplation - low score
            "2": "5",   # Contemplation - high score
            "3": "4",   # Action - high score
            "4": "3",   # Omitted question
            "5": "2",   # Precontemplation - low score
            "6": "5",   # Maintenance - high score
            "7": "4",   # Action - high score
            "8": "5",   # Contemplation - high score
            "9": "3",   # Omitted question
            "10": "4",  # Action - high score
            "11": "2",  # Precontemplation - low score
            "12": "5",  # Contemplation - high score
            "13": "2",  # Precontemplation - low score
            "14": "4",  # Action - high score
            "15": "5",  # Contemplation - high score
            "16": "5",  # Maintenance - high score
            "17": "4",  # Action - high score
            "18": "5",  # Maintenance - high score
            "19": "5",  # Contemplation - high score
            "20": "3",  # Omitted question
            "21": "5",  # Contemplation - high score
            "22": "5",  # Maintenance - high score
            "23": "2",  # Precontemplation - low score
            "24": "5",  # Contemplation - high score
            "25": "4",  # Action - high score
            "26": "2",  # Precontemplation - low score
            "27": "5",  # Maintenance - high score
            "28": "5",  # Maintenance - high score
            "29": "2",  # Precontemplation - low score
            "30": "4",  # Action - high score
            "31": "3",  # Omitted question
            "32": "5"   # Maintenance - high score
        }
    
    elif stage_name == "Ação":
        # Maximum readiness score: Very Low PC, Very High C, A, M
        return {
            "1": "1",   # Precontemplation - very low score
            "2": "5",   # Contemplation - maximum score
            "3": "5",   # Action - maximum score
            "4": "3",   # Omitted question
            "5": "1",   # Precontemplation - very low score
            "6": "5",   # Maintenance - maximum score
            "7": "5",   # Action - maximum score
            "8": "5",   # Contemplation - maximum score
            "9": "3",   # Omitted question
            "10": "5",  # Action - maximum score
            "11": "1",  # Precontemplation - very low score
            "12": "5",  # Contemplation - maximum score
            "13": "1",  # Precontemplation - very low score
            "14": "5",  # Action - maximum score
            "15": "5",  # Contemplation - maximum score
            "16": "5",  # Maintenance - maximum score
            "17": "5",  # Action - maximum score
            "18": "5",  # Maintenance - maximum score
            "19": "5",  # Contemplation - maximum score
            "20": "3",  # Omitted question
            "21": "5",  # Contemplation - maximum score
            "22": "5",  # Maintenance - maximum score
            "23": "1",  # Precontemplation - very low score
            "24": "5",  # Contemplation - maximum score
            "25": "5",  # Action - maximum score
            "26": "1",  # Precontemplation - very low score
            "27": "5",  # Maintenance - maximum score
            "28": "5",  # Maintenance - maximum score
            "29": "1",  # Precontemplation - very low score
            "30": "5",  # Action - maximum score
            "31": "3",  # Omitted question
            "32": "5"   # Maintenance - maximum score
        }


def profiles():
    return [(level, create_stage_test_data(level)) for level in LEVELS]


if __name__ == '__main__':
    run_cli('form1')
