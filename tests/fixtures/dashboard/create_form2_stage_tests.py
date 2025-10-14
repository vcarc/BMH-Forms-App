#!/usr/bin/env python3
"""
Create test form results for all possible scoring levels for patient Neula Catão - Form2
"""

import os
import pymysql
import json
import uuid
import secrets
import string
from datetime import datetime, timedelta
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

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

def calculate_form2_result(level_name, form_data):
    """Calculate the result data for specific level"""
    
    # Category mapping for form2
    CATEGORY_MAPPING = {
        "ambiente_fisico": [1, 2, 3],
        "nutricao_estilo_vida": [4, 5, 6],
        "bem_estar_mental_emocional": [7, 8, 9],
        "realizacao_proposito": [10, 11, 12],
        "atividade_fisica_fitness": [13, 14, 15],
        "sono_repouso": [16, 17, 18]
    }
    
    # Calculate category scores
    category_scores = {}
    for category, questions in CATEGORY_MAPPING.items():
        total = 0
        for q_num in questions:
            total += int(form_data[str(q_num)])
        category_scores[category] = total
    
    # Calculate total score
    total_score = sum(category_scores.values())
    
    # Define all levels with their styling information
    all_levels = [
        {
            "name": "Muito Baixo",
            "range": [18, 32],
            "color": "rgb(239, 68, 68)",
            "label": "18-32 pontos",
            "badge_class": "bg-red-100 text-red-500",
            "description": "Pontuação muito baixa - precisa de atenção urgente"
        },
        {
            "name": "Baixo",
            "range": [33, 47],
            "color": "rgb(249, 115, 22)",
            "label": "33-47 pontos",
            "badge_class": "bg-orange-100 text-orange-500",
            "description": "Pontuação baixa - precisa de melhorias"
        },
        {
            "name": "Médio",
            "range": [48, 62],
            "color": "rgb(234, 179, 8)",
            "label": "48-62 pontos",
            "badge_class": "bg-yellow-100 text-yellow-500",
            "description": "Pontuação média - pode melhorar"
        },
        {
            "name": "Bom",
            "range": [63, 76],
            "color": "rgb(59, 130, 246)",
            "label": "63-76 pontos",
            "badge_class": "bg-blue-100 text-blue-500",
            "description": "Pontuação boa - está no caminho certo"
        },
        {
            "name": "Excelente",
            "range": [77, 90],
            "color": "rgb(16, 185, 129)",
            "label": "77-90 pontos",
            "badge_class": "bg-green-100 text-green-500",
            "description": "Pontuação excelente - muito bem!"
        }
    ]
    
    # Determine current level based on total score
    current_level = None
    for level in all_levels:
        min_score, max_score = level["range"]
        if min_score <= total_score <= max_score:
            current_level = level
            break
    
    # Fallback to first level if no match
    if current_level is None:
        current_level = all_levels[0]
    
    return {
        "scores": {
            "category_scores": category_scores,
            "total_score": total_score,
            "current_level": current_level,
            "all_levels": all_levels
        }
    }

def create_test_result_for_level(level_name, patient_id, email, professional_id):
    """Create a test form result for specific level"""
    print(f"\nCreating test result for level: {level_name}")
    print("-" * 50)
    
    # Get database credentials
    db_user = os.getenv('DB_USER', 'bmh-db')
    db_password = os.getenv('DB_PASSWORD', '4a4xtSyjODgOTt')
    db_host = 'localhost'
    db_name = 'bmh_db'
    
    try:
        # Connect to database
        connection = pymysql.connect(
            host=db_host,
            user=db_user,
            password=db_password,
            database=db_name,
            charset='utf8mb4'
        )
        
        with connection.cursor() as cursor:
            # Create form data and result data
            form_data = create_form2_test_data(level_name)
            result_data = calculate_form2_result(level_name, form_data)
            
            print(f"📊 Form data created with total score: {result_data['scores']['total_score']}")
            print(f"🎯 Expected level: {level_name}")
            print(f"✅ Actual level: {result_data['scores']['current_level']['name']}")
            
            # Generate required fields
            short_id = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))
            share_id = str(uuid.uuid4())
            share_token = secrets.token_urlsafe(32)
            form_token = secrets.token_urlsafe(32)
            
            # Insert the form result
            insert_query = """
                INSERT INTO form_result 
                (form_name, form_data, result_data, user_identifier, professional_id, created_at, 
                 share_token, share_id, short_id, patient_id, form_token, submission_status) 
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            
            cursor.execute(insert_query, (
                'form2',
                json.dumps(form_data),
                json.dumps(result_data),
                email,
                str(professional_id),
                datetime.utcnow(),
                share_token,
                share_id,
                short_id,
                patient_id,
                form_token,
                'completed'
            ))
            
            # Get the inserted ID
            form_result_id = cursor.lastrowid
            
            # Commit the transaction
            connection.commit()
            
            print(f"✅ Test result created successfully!")
            print(f"   Form Result ID: {form_result_id}")
            print(f"   Level: {result_data['scores']['current_level']['name']}")
            print(f"   Total Score: {result_data['scores']['total_score']}")
            print(f"   Created at: {datetime.utcnow()}")
            
            return form_result_id
            
    except Exception as e:
        print(f"❌ Error creating test result for {level_name}: {e}")
        return None
    
    finally:
        if 'connection' in locals():
            connection.close()

def main():
    """Main function to create test results for all levels"""
    print("Creating test results for all possible scoring levels - Form2")
    print("=" * 70)
    
    # Get database credentials
    db_user = os.getenv('DB_USER', 'bmh-db')
    db_password = os.getenv('DB_PASSWORD', '4a4xtSyjODgOTt')
    db_host = 'localhost'
    db_name = 'bmh_db'
    
    try:
        # Connect to database
        connection = pymysql.connect(
            host=db_host,
            user=db_user,
            password=db_password,
            database=db_name,
            charset='utf8mb4'
        )
        
        with connection.cursor() as cursor:
            # Get patient information
            cursor.execute("""
                SELECT id, name, email, professional_id 
                FROM patient 
                WHERE name LIKE '%neula%' AND name LIKE '%catão%'
                LIMIT 1
            """)
            patient = cursor.fetchone()
            
            if not patient:
                print("❌ Patient not found!")
                return
            
            patient_id, name, email, professional_id = patient
            print(f"✅ Found patient: {name} (ID: {patient_id}, Email: {email})")
            
            # Create test results for all levels
            levels = ["Muito Baixo", "Baixo", "Médio", "Bom", "Excelente"]
            created_results = []
            
            for level in levels:
                result_id = create_test_result_for_level(level, patient_id, email, professional_id)
                if result_id:
                    created_results.append((level, result_id))
            
            print(f"\n🎉 Summary:")
            print("=" * 30)
            print(f"Created {len(created_results)} test results:")
            for level, result_id in created_results:
                print(f"  ✅ {level}: Result ID {result_id}")
            
            # Check total results for this patient
            cursor.execute("""
                SELECT COUNT(*) FROM form_result 
                WHERE user_identifier = %s AND form_name = 'form2'
            """, (email,))
            total_results = cursor.fetchone()[0]
            print(f"\nTotal Form2 results for {name}: {total_results}")
            
    except Exception as e:
        print(f"❌ Error: {e}")
    
    finally:
        if 'connection' in locals():
            connection.close()

if __name__ == "__main__":
    main()
