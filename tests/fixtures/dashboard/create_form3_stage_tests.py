#!/usr/bin/env python3
"""
Create test form results for all possible scoring levels for patient Neula Catão - Form3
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

def calculate_form3_result(level_name, form_data):
    """Calculate the result data for specific level"""
    
    # Convert both keys and values to integers
    answers = {int(k): int(v) for k, v in form_data.items()}
    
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
            "percentage": round(segment_total / total_score * 100, 2) if total_score > 0 else 0,
            "distribuicao": round(segment_total / total_score * 100, 2) if total_score > 0 else 0
        }
    
    max_possible_score = len(answers) * 4  # Maximum possible score (4 per question)
    
    # Define all levels for gauge display and animation
    all_levels = [
        {
            "name": "Muito Baixo",
            "range": (0, 19),
            "color": "#4CAF50",  # Green
            "badge_class": "bg-green-100 text-green-800",
            "description": "Pessoas mais saudáveis, com menor chance de terem hipersensibilidades"
        },
        {
            "name": "Baixo",
            "range": (20, 30),
            "color": "#FF9800",  # Orange
            "badge_class": "bg-orange-100 text-orange-800",
            "description": "Indicativo de existência de hipersensibilidades"
        },
        {
            "name": "Alto",
            "range": (31, 100),
            "color": "#F44336",  # Red
            "badge_class": "bg-red-100 text-red-800",
            "description": "Absoluta certeza da existência de hipersensibilidade"
        },
        {
            "name": "Muito Alto",
            "range": (101, 264),
            "color": "#9C27B0",  # Purple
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
    
    # Initialize all score levels
    for score in range(5):  # 0, 1, 2, 3, 4
        symptoms_by_score[score] = []
    
    # Process all questions (1-66)
    for question_id in range(1, 67):  # Questions are 1-indexed
        answer = answers.get(question_id, 0)  # Default to 0 if not answered
        
        # Create a simple question text for testing
        question_text = f"Sintoma {question_id}"
        category = "teste"  # Default category for testing
        
        symptoms_by_score[answer].append({
            "question_id": question_id,
            "text": question_text,
            "category": category,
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
            form_data = create_form3_test_data(level_name)
            result_data = calculate_form3_result(level_name, form_data)
            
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
                'form3',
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
    print("Creating test results for all possible scoring levels - Form3")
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
            levels = ["Muito Baixo", "Baixo", "Alto", "Muito Alto"]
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
                WHERE user_identifier = %s AND form_name = 'form3'
            """, (email,))
            total_results = cursor.fetchone()[0]
            print(f"\nTotal Form3 results for {name}: {total_results}")
            
    except Exception as e:
        print(f"❌ Error: {e}")
    
    finally:
        if 'connection' in locals():
            connection.close()

if __name__ == "__main__":
    main()
