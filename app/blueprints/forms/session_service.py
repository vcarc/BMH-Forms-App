"""
Form Session Service - Session state management for form workflows.

This module handles all session-related operations for form completion:
- Session creation and lifecycle management
- Answer storage and retrieval during form completion
- Session expiration and cleanup
- Token validation for form instance matching
- Multi-form session support (form1, form2, form3, form4)

Single Responsibility: Manage form session state during form completion workflow.

Design Notes:
- Sessions store answers temporarily during form completion
- Answers are persisted to database only when form is completed
- Sessions expire based on FORM_LINK_EXPIRATION_HOURS config
- Each form_name has its own session namespace (supports multiple forms)
- Token validation ensures session matches current form instance
"""

# ============================================================================
# IMPORTS
# ============================================================================

from flask import session, current_app
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
import logging

# ============================================================================
# LOGGING SETUP
# ============================================================================

logger = logging.getLogger(__name__)


# ============================================================================
# FORM SESSION SERVICE CLASS
# ============================================================================

class FormSessionService:
    """
    Service class for managing form session state.
    
    This service handles all session operations for form workflows, including
    session creation, answer storage, token validation, and cleanup. Sessions
    are stored in Flask's session object under the 'form_sessions' key, with
    each form_name having its own namespace.
    
    Responsibilities:
    - Create and manage form sessions
    - Store and retrieve answers during form completion
    - Validate session tokens (form instance matching)
    - Handle session expiration and cleanup
    - Support multiple concurrent form sessions
    
    Session Structure:
        session['form_sessions'] = {
            'form1': {
                'token': '...',
                'professional_id': 123,
                'patient_id': 456,
                'form_name': 'form1',
                'user_email': 'user@example.com',
                'created_at': '2024-01-01T00:00:00',
                'last_activity': '2024-01-01T00:00:00',
                'answers': {'1': 3, '2': 4, ...}
            },
            'form2': {...}
        }
    """
    
    # Session key in Flask session object
    SESSION_KEY = 'form_sessions'
    
    # ========================================================================
    # SECTION 1: CONFIGURATION AND UTILITIES
    # ========================================================================
    
    @classmethod
    def get_session_timeout_hours(cls) -> int:
        """
        Get session timeout hours from application configuration.
        
        Session timeout should match form link expiration time to ensure
        sessions remain valid as long as the form link is valid. This prevents
        scenarios where a user's session expires before the form link does.
        
        Returns:
            int: Session timeout in hours (default: 168 = 7 days)
            
        Note:
            Returns default value if called outside Flask app context (e.g., during
            module import). This allows the method to be called safely during
            initialization.
        """
        try:
            return current_app.config.get('FORM_LINK_EXPIRATION_HOURS', 168)
        except RuntimeError:
            # Outside app context (e.g., during import), return default
            return 168
    
    # ========================================================================
    # SECTION 2: SESSION LIFECYCLE MANAGEMENT
    # ========================================================================
    
    @classmethod
    def create_session(cls, token: str, professional_id: int, form_name: str, 
                      patient_id: Optional[int], user_email: str) -> bool:
        """
        Create a new form session for a form instance.
        
        This method initializes a new session entry for a specific form. The
        session stores form metadata (token, IDs) and an empty answers dictionary
        that will be populated as the user progresses through the form.
        
        Args:
            token: Form instance token (unique identifier for this form instance)
            professional_id: Professional ID who sent the form
            form_name: Name of the form (e.g., 'form1', 'form2', 'form3', 'form4')
            patient_id: Patient database ID (None for self-evaluations)
            user_email: User email identifier
            
        Returns:
            bool: True if session created successfully, False on error
            
        Note:
            If a session already exists for this form_name, it will be overwritten.
            This is intentional - allows starting fresh if user re-accesses form.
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
                'answers': {}
            }
            
            if cls.SESSION_KEY not in session:
                session[cls.SESSION_KEY] = {}
            
            session[cls.SESSION_KEY][form_name] = session_data
            session.modified = True  # Required for Flask to persist changes
            
            logger.info("Created session for %s, token: %s...", form_name, token[:8])
            return True
            
        except Exception as e:
            logger.error("Error creating session for %s: %s", form_name, e, exc_info=True)
            return False
    
    @classmethod
    def get_session(cls, form_name: str) -> Optional[Dict[str, Any]]:
        """
        Get current session data for a form, with expiration check.
        
        This method retrieves the session data for a form and automatically
        handles expiration. If the session exists but is expired, it is
        cleared and None is returned. If valid, the last_activity timestamp
        is updated to reflect current access.
        
        Args:
            form_name: Name of the form to retrieve session for
            
        Returns:
            Dict containing session data (token, IDs, answers, etc.) or None
            if no session exists or session is expired
            
        Note:
            This method automatically cleans up expired sessions. The last_activity
            update ensures active sessions don't expire while user is working.
        """
        try:
            if cls.SESSION_KEY not in session:
                return None
            
            form_sessions = session[cls.SESSION_KEY]
            if form_name not in form_sessions:
                return None
            
            session_data = form_sessions[form_name]
            
            if cls._is_session_expired(session_data):
                cls.clear_session(form_name)
                logger.debug("Session expired and cleared: form=%s", form_name)
                return None
            
            session_data['last_activity'] = datetime.utcnow().isoformat()
            session[cls.SESSION_KEY][form_name] = session_data
            session.modified = True  # Required for Flask to persist changes
            
            return session_data
            
        except Exception as e:
            logger.error("Error getting session for %s: %s", form_name, e, exc_info=True)
            return None
    
    @classmethod
    def clear_session(cls, form_name: str) -> bool:
        """
        Clear session data for a specific form.
        
        This method removes the session entry for the given form_name. Used
        when form is completed, user starts fresh, or session needs cleanup.
        
        Args:
            form_name: Name of the form to clear session for
            
        Returns:
            bool: True if cleared successfully (or if no session existed)
            
        Note:
            This method is idempotent - safe to call even if session doesn't exist.
        """
        try:
            if cls.SESSION_KEY in session and form_name in session[cls.SESSION_KEY]:
                del session[cls.SESSION_KEY][form_name]
                session.modified = True
                logger.info("Cleared session for %s", form_name)
            return True
            
        except Exception as e:
            logger.error("Error clearing session for %s: %s", form_name, e, exc_info=True)
            return False
    
    @classmethod
    def clear_session_by_token(cls, form_name: str, token: str) -> bool:
        """
        Clear session for a form, with token-aware cleanup for self-evaluations.
        
        This method is designed for self-evaluation scenarios where multiple
        form instances can exist for the same form_name. It always clears the
        session if it exists, regardless of token match, to ensure clean state
        when switching between form instances.
        
        Args:
            form_name: Name of the form to clear session for
            token: Token to check against session token (for logging purposes)
            
        Returns:
            bool: True if cleared successfully (or if no session existed)
            
        Use Case:
            Self-evaluations can have multiple pending instances of the same form.
            When user starts a new instance, we need to clear any existing session
            to prevent mixing answers from different form instances.
            
        Note:
            This method always clears the session if it exists, even if token
            doesn't match. This is intentional - ensures clean state when switching
            form instances. The token parameter is used for logging/debugging.
        """
        try:
            if cls.SESSION_KEY in session and form_name in session[cls.SESSION_KEY]:
                session_data = session[cls.SESSION_KEY][form_name]
                session_token = session_data.get('token')
                
                # Always clear (intentional for self-evaluation cleanup)
                if session_token == token:
                    logger.info("Cleared session for %s with matching token %s...", form_name, token[:8])
                else:
                    logger.info("Cleared session for %s (token mismatch: %s vs %s, clearing anyway)", 
                              form_name, session_token[:8] if session_token else 'None', token[:8])
                
                del session[cls.SESSION_KEY][form_name]
                session.modified = True
            return True
            
        except Exception as e:
            logger.error("Error clearing session for %s by token: %s", form_name, e, exc_info=True)
            return False
    
    @classmethod
    def clear_all_sessions(cls) -> bool:
        """
        Clear all form sessions across all forms.
        
        This method removes the entire form_sessions namespace, clearing all
        active sessions for all forms. Useful for logout or complete reset scenarios.
        
        Returns:
            bool: True if cleared successfully (or if no sessions existed)
            
        Note:
            This method is idempotent - safe to call even if no sessions exist.
        """
        try:
            if cls.SESSION_KEY in session:
                del session[cls.SESSION_KEY]
                session.modified = True
                logger.info("Cleared all form sessions")
            return True
            
        except Exception as e:
            logger.error("Error clearing all sessions: %s", e, exc_info=True)
            return False
    
    @classmethod
    def _is_session_expired(cls, session_data: Dict[str, Any]) -> bool:
        """
        Check if a session has expired based on its creation timestamp.
        
        Sessions expire after FORM_LINK_EXPIRATION_HOURS (default: 168 hours = 7 days).
        Expiration is calculated from the session's created_at timestamp, not
        last_activity, to ensure sessions don't persist indefinitely.
        
        Args:
            session_data: Session data dictionary containing 'created_at' timestamp
            
        Returns:
            bool: True if session has expired, False if still valid
            
        Note:
            Returns True (expired) if timestamp parsing fails - fail-safe behavior
            to prevent using corrupted session data.
        """
        try:
            created_at = datetime.fromisoformat(session_data['created_at'])
            timeout_hours = cls.get_session_timeout_hours()
            expiry_time = created_at + timedelta(hours=timeout_hours)
            is_expired = datetime.utcnow() > expiry_time
            
            if is_expired:
                logger.debug("Session expired: created_at=%s, timeout_hours=%s", 
                           created_at, timeout_hours)
            
            return is_expired
            
        except Exception as e:
            logger.error("Error checking session expiry: %s", e, exc_info=True)
            # Fail-safe: assume expired if we can't parse timestamp
            return True
    
    # ========================================================================
    # SECTION 3: TOKEN VALIDATION
    # ========================================================================
    
    @classmethod
    def validate_session_token(cls, form_name: str, expected_token: str) -> bool:
        """
        Validate that session token matches the expected token from request.
        
        This method ensures the session belongs to the current form instance.
        Token validation is critical for preventing session hijacking and ensuring
        users can't mix answers from different form instances (e.g., different
        self-evaluation attempts).
        
        Args:
            form_name: Name of the form to validate session for
            expected_token: Token from the current request (URL parameter)
            
        Returns:
            bool: True if session exists and tokens match, False otherwise
            
        Use Case:
            When user accesses a form, we validate the session token matches the
            token in the URL. If tokens don't match, it means user is accessing
            a different form instance (e.g., new self-evaluation), and we should
            clear the old session and create a new one.
        """
        session_data = cls.get_session(form_name)
        if not session_data:
            return False
        
        session_token = session_data.get('token')
        tokens_match = session_token == expected_token
        
        if not tokens_match:
            logger.debug("Token mismatch for %s: session_token=%s, expected_token=%s", 
                       form_name, session_token[:8] if session_token else 'None', 
                       expected_token[:8])
        
        return tokens_match
    
    # ========================================================================
    # SECTION 4: ANSWER STORAGE AND RETRIEVAL
    # ========================================================================
    
    @classmethod
    def store_answer(cls, form_name: str, question_id: int, answer: int) -> bool:
        """
        Store an answer in the session with form-specific validation.
        
        This method validates the answer value against form-specific rules
        (e.g., answer range) before storing. Answers are stored in the session
        and only persisted to database when the form is completed.
        
        Args:
            form_name: Name of the form (e.g., 'form1', 'form2')
            question_id: Question number (1-indexed)
            answer: Answer value to store
            
        Returns:
            bool: True if answer stored successfully, False if validation fails
                  or session doesn't exist
            
        Workflow:
            1. Validate session exists for form_name
            2. Validate answer value against form-specific rules
            3. Ensure answers dictionary exists in session
            4. Store answer with question_id as key (string)
            5. Update last_activity timestamp
            6. Mark session as modified for Flask persistence
            
        Validation:
            Uses form-specific validation from validation_utils to ensure answer
            is within valid range for the form (e.g., 1-5 for Likert scales).
            
        Note:
            Fails fast on validation errors - doesn't silently corrupt data.
            Import validation_utils here to avoid circular dependencies.
        """
        try:
            if cls.SESSION_KEY not in session or form_name not in session[cls.SESSION_KEY]:
                logger.warning("No session found for %s, cannot store answer", form_name)
                return False
            
            from .validation_utils import validate_answer  # Avoid circular dependencies
            
            is_valid, error_msg = validate_answer(form_name, answer)
            if not is_valid:
                logger.error("Answer validation failed for %s Q%s: %s", 
                           form_name, question_id, error_msg)
                return False
            
            if 'answers' not in session[cls.SESSION_KEY][form_name]:
                session[cls.SESSION_KEY][form_name]['answers'] = {}
            
            session[cls.SESSION_KEY][form_name]['answers'][str(question_id)] = answer
            session[cls.SESSION_KEY][form_name]['last_activity'] = datetime.utcnow().isoformat()
            session.modified = True  # Required for Flask to persist changes
            
            logger.debug("Stored answer Q%s=%s for %s", question_id, answer, form_name)
            return True
            
        except Exception as e:
            logger.error("Error storing answer for %s Q%s: %s", form_name, question_id, e, exc_info=True)
            return False
    
    @classmethod
    def get_answer(cls, form_name: str, question_id: int) -> Optional[int]:
        """
        Get a specific answer from the session.
        
        Retrieves the stored answer for a specific question. Returns None if
        the question hasn't been answered yet or if the session doesn't exist.
        
        Args:
            form_name: Name of the form to get answer from
            question_id: Question number to retrieve answer for
            
        Returns:
            int: Answer value if found, None if not answered or session doesn't exist
            
        Use Case:
            Used when displaying a question page to show the user's previous
            answer if they've already answered it (e.g., when navigating back).
        """
        try:
            if (cls.SESSION_KEY not in session or 
                form_name not in session[cls.SESSION_KEY] or
                'answers' not in session[cls.SESSION_KEY][form_name]):
                return None
            
            answer = session[cls.SESSION_KEY][form_name]['answers'].get(str(question_id))
            logger.debug("Retrieved answer Q%s=%s for %s", question_id, answer, form_name)
            return answer
            
        except Exception as e:
            logger.error("Error retrieving answer for %s Q%s: %s", form_name, question_id, e, exc_info=True)
            return None
    
    @classmethod
    def get_all_answers(cls, form_name: str) -> Dict[str, int]:
        """
        Get all answers from the session for a form.
        
        Returns a dictionary of all stored answers, with question_id (string)
        as keys and answer values as values. Used when completing a form to
        retrieve all answers for database persistence.
        
        Args:
            form_name: Name of the form to get all answers from
            
        Returns:
            Dict[str, int]: Dictionary mapping question_id (string) to answer (int).
                          Returns empty dict if no answers or session doesn't exist.
                          
        Use Case:
            Called during form completion to retrieve all answers from session
            before persisting them to the database. Also used for progress
            tracking and validation.
        """
        try:
            if (cls.SESSION_KEY not in session or 
                form_name not in session[cls.SESSION_KEY] or
                'answers' not in session[cls.SESSION_KEY][form_name]):
                return {}
            
            answers = session[cls.SESSION_KEY][form_name]['answers'].copy()
            logger.debug("Retrieved all answers for %s: %s answers", form_name, len(answers))
            return answers
            
        except Exception as e:
            logger.error("Error retrieving all answers for %s: %s", form_name, e, exc_info=True)
            return {}
    
    @classmethod
    def get_latest_answered_question(cls, form_name: str) -> int:
        """
        Get the highest numbered question that has been answered.
        
        This method determines the last question the user answered, which is
        used for resume functionality - redirecting users back to where they
        left off when they return to a form.
        
        Args:
            form_name: Name of the form to check progress for
            
        Returns:
            int: Highest answered question number (1-indexed), or 0 if no
                 questions have been answered yet
                 
        Use Case:
            Used in intro page handling to determine if user has progress to
            resume. If latest_question > 0, redirect to that question instead
            of showing intro page.
            
        Note:
            Returns 0 (not None) to make numeric comparisons easier in calling code.
        """
        try:
            answers = cls.get_all_answers(form_name)
            if not answers:
                return 0
            
            answered_questions = [int(q_id) for q_id in answers.keys()]
            latest = max(answered_questions) if answered_questions else 0
            
            logger.debug("Latest answered question for %s: %s", form_name, latest)
            return latest
            
        except Exception as e:
            logger.error("Error getting latest answered question for %s: %s", form_name, e, exc_info=True)
            return 0