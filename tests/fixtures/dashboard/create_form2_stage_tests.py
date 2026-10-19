"""Synthetic dashboard score profiles; no database access at import time.

Run with python -m tests.fixtures.dashboard.create_form2_stage_tests
inside the configured local development environment.
"""

from tests.fixtures.dashboard.seed import run_cli

LEVELS = ('Muito Baixo', 'Baixo', 'Médio', 'Bom', 'Excelente')

def create_form2_test_data(level_name):
    """Create test form data for specific scoring level"""
    
    if level_name == "Muito Baixo":
        # Target score: 18-32 points (all 1s and 2s)
        return {
            "1": "1",   # Ambiente Físico - very low
            "2": "1",   # Ambiente Físico - very low
            "3": "1",   # Ambiente Físico - very low
            "4": "2",   # Nutrição & Estilo de Vida - low
            "5": "2",   # Nutrição & Estilo de Vida - low
            "6": "2",   # Nutrição & Estilo de Vida - low
            "7": "1",   # Bem-Estar Mental & Emocional - very low
            "8": "1",   # Bem-Estar Mental & Emocional - very low
            "9": "1",   # Bem-Estar Mental & Emocional - very low
            "10": "2",  # Realização e Propósito - low
            "11": "2",  # Realização e Propósito - low
            "12": "2",  # Realização e Propósito - low
            "13": "1",  # Atividade Física e Fitness - very low
            "14": "1",  # Atividade Física e Fitness - very low
            "15": "1",  # Atividade Física e Fitness - very low
            "16": "2",  # Sono e Repouso - low
            "17": "2",  # Sono e Repouso - low
            "18": "2"   # Sono e Repouso - low
        }
    
    elif level_name == "Baixo":
        # Target score: 33-47 points (mix of 2s and 3s)
        return {
            "1": "2",   # Ambiente Físico - low
            "2": "3",   # Ambiente Físico - medium
            "3": "2",   # Ambiente Físico - low
            "4": "3",   # Nutrição & Estilo de Vida - medium
            "5": "2",   # Nutrição & Estilo de Vida - low
            "6": "3",   # Nutrição & Estilo de Vida - medium
            "7": "2",   # Bem-Estar Mental & Emocional - low
            "8": "3",   # Bem-Estar Mental & Emocional - medium
            "9": "2",   # Bem-Estar Mental & Emocional - low
            "10": "3",  # Realização e Propósito - medium
            "11": "2",  # Realização e Propósito - low
            "12": "3",  # Realização e Propósito - medium
            "13": "2",  # Atividade Física e Fitness - low
            "14": "3",  # Atividade Física e Fitness - medium
            "15": "2",  # Atividade Física e Fitness - low
            "16": "3",  # Sono e Repouso - medium
            "17": "2",  # Sono e Repouso - low
            "18": "3"   # Sono e Repouso - medium
        }
    
    elif level_name == "Médio":
        # Target score: 48-62 points (mostly 3s with some 4s)
        return {
            "1": "3",   # Ambiente Físico - medium
            "2": "3",   # Ambiente Físico - medium
            "3": "3",   # Ambiente Físico - medium
            "4": "3",   # Nutrição & Estilo de Vida - medium
            "5": "4",   # Nutrição & Estilo de Vida - high
            "6": "3",   # Nutrição & Estilo de Vida - medium
            "7": "3",   # Bem-Estar Mental & Emocional - medium
            "8": "3",   # Bem-Estar Mental & Emocional - medium
            "9": "4",   # Bem-Estar Mental & Emocional - high
            "10": "3",  # Realização e Propósito - medium
            "11": "3",  # Realização e Propósito - medium
            "12": "3",  # Realização e Propósito - medium
            "13": "3",  # Atividade Física e Fitness - medium
            "14": "3",  # Atividade Física e Fitness - medium
            "15": "4",  # Atividade Física e Fitness - high
            "16": "3",  # Sono e Repouso - medium
            "17": "3",  # Sono e Repouso - medium
            "18": "3"   # Sono e Repouso - medium
        }
    
    elif level_name == "Bom":
        # Target score: 63-76 points (mostly 4s with some 5s)
        return {
            "1": "4",   # Ambiente Físico - high
            "2": "4",   # Ambiente Físico - high
            "3": "4",   # Ambiente Físico - high
            "4": "4",   # Nutrição & Estilo de Vida - high
            "5": "4",   # Nutrição & Estilo de Vida - high
            "6": "5",   # Nutrição & Estilo de Vida - very high
            "7": "4",   # Bem-Estar Mental & Emocional - high
            "8": "4",   # Bem-Estar Mental & Emocional - high
            "9": "4",   # Bem-Estar Mental & Emocional - high
            "10": "4",  # Realização e Propósito - high
            "11": "5",  # Realização e Propósito - very high
            "12": "4",  # Realização e Propósito - high
            "13": "4",  # Atividade Física e Fitness - high
            "14": "4",  # Atividade Física e Fitness - high
            "15": "4",  # Atividade Física e Fitness - high
            "16": "4",  # Sono e Repouso - high
            "17": "5",  # Sono e Repouso - very high
            "18": "4"   # Sono e Repouso - high
        }
    
    elif level_name == "Excelente":
        # Target score: 77-90 points (mostly 5s)
        return {
            "1": "5",   # Ambiente Físico - maximum
            "2": "5",   # Ambiente Físico - maximum
            "3": "5",   # Ambiente Físico - maximum
            "4": "5",   # Nutrição & Estilo de Vida - maximum
            "5": "5",   # Nutrição & Estilo de Vida - maximum
            "6": "5",   # Nutrição & Estilo de Vida - maximum
            "7": "5",   # Bem-Estar Mental & Emocional - maximum
            "8": "5",   # Bem-Estar Mental & Emocional - maximum
            "9": "5",   # Bem-Estar Mental & Emocional - maximum
            "10": "5",  # Realização e Propósito - maximum
            "11": "5",  # Realização e Propósito - maximum
            "12": "5",  # Realização e Propósito - maximum
            "13": "5",  # Atividade Física e Fitness - maximum
            "14": "5",  # Atividade Física e Fitness - maximum
            "15": "5",  # Atividade Física e Fitness - maximum
            "16": "5",  # Sono e Repouso - maximum
            "17": "5",  # Sono e Repouso - maximum
            "18": "5"   # Sono e Repouso - maximum
        }


def profiles():
    return [(level, create_form2_test_data(level)) for level in LEVELS]


if __name__ == '__main__':
    run_cli('form2')
