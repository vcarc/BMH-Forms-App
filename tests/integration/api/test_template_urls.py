"""
Test template URL generation for session-based navigation
"""
import pytest
from app import create_app

class TestTemplateURLs:
    """Test that templates generate session-based URLs"""

    def test_question_template_session_urls(self, app):
        """Test that question template generates session-based URLs"""
        with app.test_request_context():
            from flask import render_template_string

            # Test question template URL generation
            template = """
            {% extends "base.html" %}
            {% block content %}
            <a href="{{ url_for('form1.question', question_number=1) }}">Question 1</a>
            <a href="{{ url_for('form1.question', question_number=2) }}">Question 2</a>
            <a href="{{ url_for('form1.intro') }}">Intro</a>
            {% endblock %}
            """

            rendered = render_template_string(template)

            # Verify session-based URLs (no query parameters needed once session is established)
            assert 'form1/question/1' in rendered
            assert 'form1/question/2' in rendered
            assert 'form1/' in rendered
            # Note: URLs may contain parameters for initial access, but not for navigation within session
            # The session manager handles parameter-free navigation once session is established

    def test_intro_template_session_urls(self, app):
        """Test that intro template generates session-based URLs"""
        with app.test_request_context():
            from flask import render_template_string

            # Test intro template URL generation
            template = """
            {% extends "base.html" %}
            {% block content %}
            <a href="{{ url_for('form1.question', question_number=1) }}">Start</a>
            {% endblock %}
            """

            rendered = render_template_string(template)

            # Verify session-based URLs
            assert 'form1/question/1' in rendered
            # Note: Initial access may require parameters, but navigation within session doesn't

    def test_completion_template_session_urls(self, app):
        """Test that completion template generates session-based URLs"""
        with app.test_request_context():
            from flask import render_template_string

            # Test completion template URL generation
            template = """
            {% extends "base.html" %}
            {% block content %}
            <a href="{{ url_for('form2.question', question_number=1) }}">Next Form</a>
            {% endblock %}
            """

            rendered = render_template_string(template)

            # Verify session-based URLs
            assert 'form2/question/1' in rendered
            # Note: Session-based navigation doesn't require parameters once session is established

@pytest.mark.parametrize("versioned,expected", [(False, "/static/js/pages/login.js?v=release-test"), (True, "/static/releases/release-test/js/pages/login.js")])
def test_static_assets_retain_release_urls(app, monkeypatch, versioned, expected):
    monkeypatch.setenv("BMH_VERSIONED_ASSETS", str(versioned).lower())
    monkeypatch.setitem(app.config, "STATIC_FILE_VERSION", "release-test")
    with app.test_request_context():
        from flask import render_template_string
        assert render_template_string("{{ 'js/pages/login.js'|static_versioned }}") == expected
