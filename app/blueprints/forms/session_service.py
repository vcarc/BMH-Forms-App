"""
Clean, simple session management for forms.
Single responsibility: manage form session state.
"""
from flask import session, current_app
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, Tuple
import logging

logger = logging.getLogger(__name__)


class FormSessionService:
    """Simple session management for form workflows."""
    
    SESSION_KEY = 'form_sessions'
    
    @classmethod
    def get_session_timeout_hours(cls) -> int:
        """
        Get session timeout hours from config.
        Form sessions should match form link expiration time.
        """
        try:
            return current_app.config.get('FORM_LINK_EXPIRATION_HOURS', 168)
        except RuntimeError:
            # Outside app context (e.g., during import), return default
            return 168
    
    @classmethod
    def create_session(cls, token: str, professional_id: int, form_name: str, 
                      patient_id: int, user_email: str) -> bool:
        """
        Create a new form session.
        
        Args:
            token: Form instance token
            professional_id: Professional who sent the form
            form_name: Name of the form (form1, form2, etc.)
            patient_id: Patient database ID
            user_email: Patient email
            
        Returns:
            bool: True if session created successfully
        """
        try:
            session_data = {
                'token': token,
                'professional_id': professional_id,
                'patient_id': patient_id,
                'form_name': form_name,
                'user_email': user_email,
                'created_at': datetime.utcnow().isoformat(),
                'last_activity': datetime.utcnow().isoformat(),
                'answers': {}  # Store answers in session
            }
            
            # Initialize session storage if needed
            if cls.SESSION_KEY not in session:
                session[cls.SESSION_KEY] = {}
            
            # Store form session
            session[cls.SESSION_KEY][form_name] = session_data
            session.modified = True
            
            logger.info(f"Created session for {form_name}, token: {token[:8]}...")
            return True
            
        except Exception as e:
            logger.error(f"Error creating session for {form_name}: {e}")
            return False
    
    @classmethod
    def get_session(cls, form_name: str) -> Optional[Dict[str, Any]]:
        """
        Get current session data for a form.
        
        Args:
            form_name: Name of the form
            
        Returns:
            Session data dict or None if no valid session
        """
        try:
            if cls.SESSION_KEY not in session:
                return None
            
            form_sessions = session[cls.SESSION_KEY]
            if form_name not in form_sessions:
                return None
            
            session_data = form_sessions[form_name]
            
            # Check if session is expired
            if cls._is_session_expired(session_data):
                cls.clear_session(form_name)
                return None
            
            # Update last activity
            session_data['last_activity'] = datetime.utcnow().isoformat()
            session[cls.SESSION_KEY][form_name] = session_data
            session.modified = True
            
            return session_data
            
        except Exception as e:
            logger.error(f"Error getting session for {form_name}: {e}")
            return None
    
    @classmethod
    def clear_session(cls, form_name: str) -> bool:
        """
        Clear session data for a specific form.
        
        Args:
            form_name: Name of the form
            
        Returns:
            bool: True if cleared successfully
        """
        try:
            if cls.SESSION_KEY in session and form_name in session[cls.SESSION_KEY]:
                del session[cls.SESSION_KEY][form_name]
                session.modified = True
                logger.info(f"Cleared session for {form_name}")
            return True
            
        except Exception as e:
            logger.error(f"Error clearing session for {form_name}: {e}")
            return False
    
    @classmethod
    def clear_all_sessions(cls) -> bool:
        """
        Clear all form sessions.
        
        Returns:
            bool: True if cleared successfully
        """
        try:
            if cls.SESSION_KEY in session:
                del session[cls.SESSION_KEY]
                session.modified = True
                logger.info("Cleared all form sessions")
            return True
            
        except Exception as e:
            logger.error(f"Error clearing all sessions: {e}")
            return False
    
    @classmethod
    def _is_session_expired(cls, session_data: Dict[str, Any]) -> bool:
        """
        Check if session has expired.
        
        Args:
            session_data: Session data dict
            
        Returns:
            bool: True if expired
        """
        try:
            created_at = datetime.fromisoformat(session_data['created_at'])
            timeout_hours = cls.get_session_timeout_hours()
            expiry_time = created_at + timedelta(hours=timeout_hours)
            return datetime.utcnow() > expiry_time
            
        except Exception as e:
            logger.error(f"Error checking session expiry: {e}")
            return True  # Assume expired if we can't parse
    
    @classmethod
    def validate_session_token(cls, form_name: str, expected_token: str) -> bool:
        """
        Validate that session token matches expected token.
        
        Args:
            form_name: Name of the form
            expected_token: Token from request
            
        Returns:
            bool: True if tokens match
        """
        session_data = cls.get_session(form_name)
        if not session_data:
            return False
        
        return session_data.get('token') == expected_token
    
    @classmethod
    def store_answer(cls, form_name: str, question_id: int, answer: int) -> bool:
        """
        Store an answer in the session with form-specific validation.
        
        Args:
            form_name: Name of the form
            question_id: Question number
            answer: Answer value
            
        Returns:
            bool: True if answer stored successfully, False if validation fails
        """
        try:
            if cls.SESSION_KEY not in session or form_name not in session[cls.SESSION_KEY]:
                logger.warning(f"⚠️ SESSION: No session found for {form_name}, cannot store answer")
                return False
            
            # FIXED: Use form-specific validation instead of hardcoded range
            # Import here to avoid circular dependencies
            from .validation_utils import validate_answer
            
            is_valid, error_msg = validate_answer(form_name, answer)
            if not is_valid:
                # Fail fast - don't silently corrupt data by converting to 0
                logger.error(f"❌ SESSION: {error_msg} for question {question_id}")
                return False
            
            # Ensure answers dict exists
            if 'answers' not in session[cls.SESSION_KEY][form_name]:
                session[cls.SESSION_KEY][form_name]['answers'] = {}
            
            # Store the validated answer
            session[cls.SESSION_KEY][form_name]['answers'][str(question_id)] = answer
            session[cls.SESSION_KEY][form_name]['last_activity'] = datetime.utcnow().isoformat()
            
            # Mark session as modified for Flask
            session.modified = True
            
            logger.info(f"✅ SESSION: Stored answer Q{question_id}={answer} for {form_name}")
            return True
            
        except Exception as e:
            logger.error(f"❌ SESSION: Error storing answer for {form_name}: {e}")
            return False
    
    @classmethod
    def get_answer(cls, form_name: str, question_id: int) -> int:
        """
        Get a specific answer from the session.
        
        Args:
            form_name: Name of the form
            question_id: Question number
            
        Returns:
            int: Answer value or None if not found
        """
        try:
            if (cls.SESSION_KEY not in session or 
                form_name not in session[cls.SESSION_KEY] or
                'answers' not in session[cls.SESSION_KEY][form_name]):
                return None
            
            answer = session[cls.SESSION_KEY][form_name]['answers'].get(str(question_id))
            logger.info(f"🔍 SESSION: Retrieved answer Q{question_id}={answer} for {form_name}")
            return answer
            
        except Exception as e:
            logger.error(f"❌ SESSION: Error retrieving answer for {form_name}: {e}")
            return None
    
    @classmethod
    def get_all_answers(cls, form_name: str) -> dict:
        """
        Get all answers from the session.
        
        Args:
            form_name: Name of the form
            
        Returns:
            dict: Dictionary of answers {question_id: answer}
        """
        try:
            if (cls.SESSION_KEY not in session or 
                form_name not in session[cls.SESSION_KEY] or
                'answers' not in session[cls.SESSION_KEY][form_name]):
                return {}
            
            answers = session[cls.SESSION_KEY][form_name]['answers']
            logger.info(f"🔍 SESSION: Retrieved all answers for {form_name}: {answers}")
            return answers
            
        except Exception as e:
            logger.error(f"❌ SESSION: Error retrieving all answers for {form_name}: {e}")
            return {}
    
    @classmethod
    def get_latest_answered_question(cls, form_name: str) -> int:
        """
        Get the highest numbered question that has been answered in the session.
        
        Args:
            form_name: Name of the form
            
        Returns:
            int: Highest answered question number, or 0 if none answered
        """
        try:
            answers = cls.get_all_answers(form_name)
            if not answers:
                return 0
            
            # Get the highest question number that has been answered
            answered_questions = [int(q_id) for q_id in answers.keys()]
            latest = max(answered_questions) if answered_questions else 0
            
            logger.info(f"🔍 SESSION: Latest answered question for {form_name}: {latest}")
            return latest
            
        except Exception as e:
            logger.error(f"❌ SESSION: Error getting latest answered question for {form_name}: {e}")
            return 0