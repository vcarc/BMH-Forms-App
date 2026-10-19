"""Synthetic dashboard score profiles; no database access at import time.

Run with python -m tests.fixtures.dashboard.create_form4_stage_tests
inside the configured local development environment.
"""

from tests.fixtures.dashboard.seed import run_cli

LEVELS = ('Normal', 'Leve', 'Moderado', 'Severo', 'Extremamente Severo')

SUBSCALES = {
    "depression": [3, 5, 10, 13, 16, 17, 21],
    "anxiety": [2, 4, 7, 9, 15, 19, 20],
    "stress": [1, 6, 8, 11, 12, 14, 18],
}

def create_form4_test_data(level_name):
    """Build complete answers whose three subscales match the requested level."""
    # Raw subscale totals; the application scorer applies the DASS-21 factor of two.
    targets = {
        'Normal': (0, 0, 0),
        'Leve': (5, 4, 6),
        'Moderado': (8, 6, 11),
        'Severo': (12, 8, 15),
        'Extremamente Severo': (21, 21, 21),
    }
    answers = {}
    for questions, total in zip(SUBSCALES.values(), targets[level_name]):
        quotient, remainder = divmod(total, len(questions))
        for index, question in enumerate(questions):
            answers[str(question)] = str(quotient + (index < remainder))
    return answers


def profiles():
    return [(level, create_form4_test_data(level)) for level in LEVELS]


if __name__ == '__main__':
    run_cli('form4')
