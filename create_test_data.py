#!/usr/bin/env python3
"""
Script to create test data for testing patient deletion functionality.
Run this script to create a test professional and patient with forms.
"""

import os
import sys
from datetime import datetime, timedelta

# Add the app directory to the Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'app'))

from app import create_app, db
from app.models import User, Patient, FormResult, UserResponse
from app.extensions import db as db_ext

def create_test_data():
    """Create test professional and patient data."""
    
    # Create Flask app context
    app = create_app()
    
    with app.app_context():
        try:
            print("🔧 Creating test data for patient deletion testing...")
            
            # 1. Create test professional
            test_professional = User(
                email="test.professional@example.com",
                cpf="12345678901",
                full_name="Dr. Test Professional",
                is_confirmed=True,
                is_admin=False
            )
            test_professional.set_password("testpass123")
            
            # Check if professional already exists
            existing_professional = User.query.filter_by(email=test_professional.email).first()
            if existing_professional:
                print(f"⚠️  Professional {test_professional.email} already exists, using existing one")
                test_professional = existing_professional
            else:
                db.session.add(test_professional)
                db.session.commit()
                print(f"✅ Created test professional: {test_professional.full_name} (ID: {test_professional.id})")
            
            # 2. Create test patient
            test_patient = Patient(
                name="João Silva Teste",
                email="joao.silva.teste@example.com",
                professional_id=test_professional.id,
                last_form_sent=datetime.utcnow() - timedelta(days=2)
            )
            
            # Check if patient already exists
            existing_patient = Patient.query.filter_by(email=test_patient.email).first()
            if existing_patient:
                print(f"⚠️  Patient {test_patient.email} already exists, using existing one")
                test_patient = existing_patient
            else:
                db.session.add(test_patient)
                db.session.commit()
                print(f"✅ Created test patient: {test_patient.name} (ID: {test_patient.id})")
            
            # 3. Create test form results for different forms
            form_names = ['form1', 'form2', 'form3', 'form4']
            form_display_names = {
                'form1': 'Escala de Estágios de Mudança',
                'form2': 'Roda da Saúde',
                'form3': 'Rastreamento Metabólico',
                'form4': 'DASS-21'
            }
            
            created_forms = []
            
            for i, form_name in enumerate(form_names):
                # Create form result
                form_result = FormResult(
                    form_name=form_name,
                    user_identifier=test_patient.email,
                    professional_id=str(test_professional.id),
                    patient_id=test_patient.id,
                    submission_status='completed' if i < 2 else 'pending',
                    created_at=datetime.utcnow() - timedelta(days=i),
                    form_data=json.dumps({
                        'question_1': 3,
                        'question_2': 4,
                        'question_3': 2,
                        'total_score': 9
                    }),
                    result_data=f"Score: {9 + i}",
                    short_id=f"test{i+1}",
                    form_token=f"test_token_{form_name}_{i+1}"
                )
                
                # Check if form result already exists
                existing_form = FormResult.query.filter_by(
                    form_name=form_name,
                    patient_id=test_patient.id,
                    professional_id=str(test_professional.id)
                ).first()
                
                if existing_form:
                    print(f"⚠️  Form {form_display_names[form_name]} already exists for patient")
                    created_forms.append(existing_form)
                else:
                    db.session.add(form_result)
                    db.session.commit()
                    print(f"✅ Created form: {form_display_names[form_name]} (ID: {form_result.id})")
                    created_forms.append(form_result)
                
                # Create user responses for this form
                for question_id in range(1, 6):  # 5 questions per form
                    user_response = UserResponse(
                        user_identifier=test_patient.email,
                        form_name=form_name,
                        question_id=question_id,
                        answer=str(3 + (question_id % 3)),  # Vary answers
                        professional_id=str(test_professional.id),
                        form_token=form_result.form_token
                    )
                    
                    # Check if response already exists
                    existing_response = UserResponse.query.filter_by(
                        user_identifier=test_patient.email,
                        form_name=form_name,
                        question_id=question_id,
                        professional_id=str(test_professional.id),
                        form_token=form_result.form_token
                    ).first()
                    
                    if not existing_response:
                        db.session.add(user_response)
                
                db.session.commit()
                print(f"   📝 Added 5 user responses for {form_display_names[form_name]}")
            
            # 4. Create a second patient for testing bulk deletion
            test_patient_2 = Patient(
                name="Maria Santos Teste",
                email="maria.santos.teste@example.com",
                professional_id=test_professional.id,
                last_form_sent=datetime.utcnow() - timedelta(days=1)
            )
            
            existing_patient_2 = Patient.query.filter_by(email=test_patient_2.email).first()
            if existing_patient_2:
                print(f"⚠️  Patient {test_patient_2.email} already exists, using existing one")
                test_patient_2 = existing_patient_2
            else:
                db.session.add(test_patient_2)
                db.session.commit()
                print(f"✅ Created second test patient: {test_patient_2.name} (ID: {test_patient_2.id})")
                
                # Create one form for the second patient
                form_result_2 = FormResult(
                    form_name='form1',
                    user_identifier=test_patient_2.email,
                    professional_id=str(test_professional.id),
                    patient_id=test_patient_2.id,
                    submission_status='completed',
                    created_at=datetime.utcnow() - timedelta(hours=12),
                    form_data=json.dumps({
                        'question_1': 2,
                        'question_2': 3,
                        'total_score': 5
                    }),
                    result_data="Score: 5",
                    short_id="test5",  # Changed to avoid duplicate
                    form_token="test_token_form1_patient2"
                )
                
                db.session.add(form_result_2)
                db.session.commit()
                print(f"✅ Created form for second patient: Escala de Estágios de Mudança (ID: {form_result_2.id})")
            
            # 5. Summary
            print("\n" + "="*60)
            print("📊 TEST DATA SUMMARY")
            print("="*60)
            print(f"👨‍⚕️  Professional: {test_professional.full_name}")
            print(f"   Email: {test_professional.email}")
            print(f"   ID: {test_professional.id}")
            print()
            print(f"👤 Patient 1: {test_patient.name}")
            print(f"   Email: {test_patient.email}")
            print(f"   ID: {test_patient.id}")
            print(f"   Forms: {len(created_forms)}")
            print()
            print(f"👤 Patient 2: {test_patient_2.name}")
            print(f"   Email: {test_patient_2.email}")
            print(f"   ID: {test_patient_2.id}")
            print(f"   Forms: 1")
            print()
            print("🧪 TESTING INSTRUCTIONS:")
            print("1. Go to Database Manager in admin panel")
            print("2. Find the test professional: Dr. Test Professional")
            print("3. Click 'Ver Detalhes' to see patients")
            print("4. Test individual patient deletion")
            print("5. Test bulk patient deletion for the professional")
            print("6. Verify cache invalidation works correctly")
            print("="*60)
            
        except Exception as e:
            print(f"❌ Error creating test data: {str(e)}")
            db.session.rollback()
            raise

def cleanup_test_data():
    """Clean up test data (optional)."""
    
    app = create_app()
    
    with app.app_context():
        try:
            print("🧹 Cleaning up test data...")
            
            # Delete test patients and their data
            test_emails = [
                "joao.silva.teste@example.com",
                "maria.santos.teste@example.com"
            ]
            
            for email in test_emails:
                patient = Patient.query.filter_by(email=email).first()
                if patient:
                    # Delete form results
                    FormResult.query.filter_by(patient_id=patient.id).delete()
                    # Delete user responses
                    UserResponse.query.filter_by(user_identifier=email).delete()
                    # Delete patient
                    db.session.delete(patient)
                    print(f"🗑️  Deleted patient: {email}")
            
            # Delete test professional
            professional = User.query.filter_by(email="test.professional@example.com").first()
            if professional:
                db.session.delete(professional)
                print("🗑️  Deleted test professional")
            
            db.session.commit()
            print("✅ Test data cleanup completed")
            
        except Exception as e:
            print(f"❌ Error cleaning up test data: {str(e)}")
            db.session.rollback()
            raise

if __name__ == "__main__":
    import json
    
    if len(sys.argv) > 1 and sys.argv[1] == "cleanup":
        cleanup_test_data()
    else:
        create_test_data()
