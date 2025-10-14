#!/usr/bin/env python3
"""
Create test form results for all possible stages for patient Neula Catão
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

def calculate_stage_result(stage_name, form_data):
    """Calculate the result data for specific stage"""
    
    # Calculate subscale means based on form data
    QUESTION_MAPPING = {
        "precontemplation": [1, 5, 11, 13, 23, 26, 29, 31],
        "contemplation": [2, 4, 8, 12, 15, 19, 21, 24],
        "action": [3, 7, 10, 14, 17, 20, 25, 30],
        "maintenance": [6, 9, 16, 18, 22, 27, 28, 32]
    }
    OMIT_QUESTIONS = [4, 9, 20, 31]
    
    subscale_means = {}
    for subscale, questions in QUESTION_MAPPING.items():
        scores = []
        for q_num in questions:
            if q_num not in OMIT_QUESTIONS:
                scores.append(int(form_data[str(q_num)]))
        subscale_means[subscale] = sum(scores) / 7
    
    readiness_score = (
        subscale_means["contemplation"] + 
        subscale_means["action"] + 
        subscale_means["maintenance"] - 
        subscale_means["precontemplation"]
    )
    
    # Determine stage based on readiness score (following official URICA guidelines)
    if readiness_score <= 8:
        actual_stage = "Pré-Contemplação"
    elif readiness_score <= 11:
        actual_stage = "Contemplação"
    elif readiness_score < 14:
        actual_stage = "Preparação / Manutenção"
    else:  # readiness_score == 14 (maximum possible score)
        actual_stage = "Ação"
    
    return {
        "scores": {
            "subscale_scores": {
                "precontemplation": [int(form_data[str(q)]) for q in QUESTION_MAPPING["precontemplation"] if q not in OMIT_QUESTIONS],
                "contemplation": [int(form_data[str(q)]) for q in QUESTION_MAPPING["contemplation"] if q not in OMIT_QUESTIONS],
                "action": [int(form_data[str(q)]) for q in QUESTION_MAPPING["action"] if q not in OMIT_QUESTIONS],
                "maintenance": [int(form_data[str(q)]) for q in QUESTION_MAPPING["maintenance"] if q not in OMIT_QUESTIONS]
            },
            "subscale_means": subscale_means,
            "readiness_score": readiness_score,
            "stage": {
                "name": actual_stage,
                "range": [14, float('inf')] if actual_stage == "Ação" else [11, 13.99] if actual_stage == "Preparação / Manutenção" else [8, 11] if actual_stage == "Contemplação" else [float('-inf'), 8],
                "color": "rgb(34, 197, 94)" if actual_stage == "Ação" else "rgb(59, 130, 246)" if actual_stage == "Preparação / Manutenção" else "rgb(249, 115, 22)" if actual_stage == "Contemplação" else "rgb(239, 68, 68)",
                "badge_class": "stage-action" if actual_stage == "Ação" else "stage-preparation" if actual_stage == "Preparação / Manutenção" else "stage-contemplation" if actual_stage == "Contemplação" else "stage-precontemplation",
                "text_color": "text-green-500" if actual_stage == "Ação" else "text-blue-500" if actual_stage == "Preparação / Manutenção" else "text-orange-500" if actual_stage == "Contemplação" else "text-red-500"
            },
            "all_stages": [
                {
                    "name": "Pré-Contemplação",
                    "range": [float('-inf'), 8],
                    "color": "rgb(239, 68, 68)",
                    "badge_class": "stage-precontemplation",
                    "text_color": "text-red-500"
                },
                {
                    "name": "Contemplação",
                    "range": [8, 11],
                    "color": "rgb(249, 115, 22)",
                    "badge_class": "stage-contemplation",
                    "text_color": "text-orange-500"
                },
                {
                    "name": "Preparação / Manutenção",
                    "range": [11, 13.99],
                    "color": "rgb(59, 130, 246)",
                    "badge_class": "stage-preparation",
                    "text_color": "text-blue-500"
                },
                {
                    "name": "Ação",
                    "range": [14, float('inf')],
                    "color": "rgb(34, 197, 94)",
                    "badge_class": "stage-action",
                    "text_color": "text-green-500"
                }
            ]
        }
    }

def create_test_result_for_stage(stage_name, patient_id, email, professional_id):
    """Create a test form result for specific stage"""
    print(f"\nCreating test result for stage: {stage_name}")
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
            form_data = create_stage_test_data(stage_name)
            result_data = calculate_stage_result(stage_name, form_data)
            
            print(f"📊 Form data created with readiness score: {result_data['scores']['readiness_score']:.2f}")
            print(f"🎯 Expected stage: {stage_name}")
            print(f"✅ Actual stage: {result_data['scores']['stage']['name']}")
            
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
                'form1',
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
            print(f"   Stage: {result_data['scores']['stage']['name']}")
            print(f"   Readiness Score: {result_data['scores']['readiness_score']:.2f}")
            print(f"   Created at: {datetime.utcnow()}")
            
            return form_result_id
            
    except Exception as e:
        print(f"❌ Error creating test result for {stage_name}: {e}")
        return None
    
    finally:
        if 'connection' in locals():
            connection.close()

def main():
    """Main function to create test results for all stages"""
    print("Creating test results for all possible stages")
    print("=" * 60)
    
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
            
            # Create test results for all stages
            stages = ["Pré-Contemplação", "Contemplação", "Preparação", "Ação"]
            created_results = []
            
            for stage in stages:
                result_id = create_test_result_for_stage(stage, patient_id, email, professional_id)
                if result_id:
                    created_results.append((stage, result_id))
            
            print(f"\n🎉 Summary:")
            print("=" * 30)
            print(f"Created {len(created_results)} test results:")
            for stage, result_id in created_results:
                print(f"  ✅ {stage}: Result ID {result_id}")
            
            # Check total results for this patient
            cursor.execute("""
                SELECT COUNT(*) FROM form_result 
                WHERE user_identifier = %s AND form_name = 'form1'
            """, (email,))
            total_results = cursor.fetchone()[0]
            print(f"\nTotal Form1 results for {name}: {total_results}")
            
    except Exception as e:
        print(f"❌ Error: {e}")
    
    finally:
        if 'connection' in locals():
            connection.close()

if __name__ == "__main__":
    main()
