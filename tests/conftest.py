"""
Test configuration and fixtures for BMH Forms App
This file contains pytest fixtures and test setup
"""

import pytest
import os
from app import create_app
from app.extensions import db, limiter
from app.models import User, CVSMember, Patient, FormResult
from werkzeug.security import generate_password_hash
from datetime import datetime
import json
import socket


@pytest.fixture(scope='session', autouse=True)
def coverage_only_in_test_processes():
    """Measure coverage in the test processes, not in helper scripts that tests start.

    pytest-cov 4 exports COV_CORE_* so every Python subprocess (hundreds of fake
    docker/aws commands) would start coverage and write its own data file.
    """
    for name in ('COV_CORE_SOURCE', 'COV_CORE_CONFIG', 'COV_CORE_DATAFILE',
                 'COV_CORE_BRANCH', 'COV_CORE_CONTEXT'):
        os.environ.pop(name, None)


@pytest.fixture(autouse=True)
def isolated_network(monkeypatch):
    """Tests cannot silently contact AWS, SMTP or arbitrary external services."""
    connect = socket.socket.connect
    lookup = socket.getaddrinfo
    allow_services = bool(os.getenv('BMH_TEST_MYSQL_PORT') or os.getenv('BMH_TEST_REDIS_PORT'))

    def guarded_connect(sock, address):
        if isinstance(address, tuple):
            if not allow_services or address[0] not in ('127.0.0.1', '::1'):
                raise AssertionError('Network disabled: use an explicit disposable service test')
        return connect(sock, address)

    def guarded_lookup(host, *args, **kwargs):
        if not allow_services or host not in ('127.0.0.1', '::1'):
            raise AssertionError('External DNS disabled in application tests')
        return lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, 'connect', guarded_connect)
    monkeypatch.setattr(socket, 'getaddrinfo', guarded_lookup)

@pytest.fixture(scope='session')
def app(tmp_path_factory):
    """Create application for the tests."""
    db_path = tmp_path_factory.mktemp("application") / "test.sqlite"

    # Test configuration
    test_config = {
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{db_path}',
        'SQLALCHEMY_TRACK_MODIFICATIONS': False,
        'SECRET_KEY': 'test-secret-key',
        'WTF_CSRF_ENABLED': False,
        'SERVER_NAME': 'localhost.localdomain',
        # Disable email for tests
        'MAIL_SERVER': None,
        'MAIL_USERNAME': None,
        'MAIL_PASSWORD': None,
        # Disable reCAPTCHA for tests
        'RECAPTCHA_SITE_KEY': None,
        'RECAPTCHA_SECRET_KEY': None,
        # Use database sessions like production
        'SESSION_TYPE': 'sqlalchemy',
        'SESSION_PERMANENT': False,
        'SESSION_USE_SIGNER': True,
        'SESSION_SQLALCHEMY_TABLE': 'test_flask_sessions',
    }

    app = create_app(test_config)

    # Set the session SQLAlchemy instance to match production
    app.config['SESSION_SQLALCHEMY'] = db

    yield app

    with app.app_context():
        db.session.remove()
        db.engine.dispose()

@pytest.fixture
def client(app):
    """Test client for the app."""
    return app.test_client()

@pytest.fixture
def runner(app):
    """CLI test runner for the app."""
    return app.test_cli_runner()

@pytest.fixture
def app_context(app):
    """Application context for tests."""
    with app.app_context():
        yield app

@pytest.fixture(autouse=True)
def setup_database(request):
    """Provision a database only when a test actually requests the real app."""
    if 'unit' in request.node.path.parts or 'app' not in request.fixturenames:
        yield
        return
    app = request.getfixturevalue('app')
    with app.app_context():
        db.create_all()
        # Each test owns its counters; requests within a test still share limits.
        assert app.config["RATELIMIT_STORAGE_URI"] == "memory://"
        limiter.reset()
        yield
        db.session.rollback()
        db.session.remove()
        db.drop_all()


def pytest_collection_modifyitems(items):
    """Keep marker selection consistent with the test directories."""
    for item in items:
        parts = item.path.parts
        for category in ('unit', 'integration', 'frontend'):
            if category in parts:
                item.add_marker(getattr(pytest.mark, category))
                break
        if 'workflows' in parts:
            item.add_marker(pytest.mark.workflow)

@pytest.fixture
def sample_cvs_member(app_context):
    """Create a sample CVS member for testing."""
    member = CVSMember(
        full_name="João Silva Santos",
        cpf="123.456.789-01",
        id_dav="DAV001"
    )
    db.session.add(member)
    db.session.commit()
    return member

@pytest.fixture(scope='session')
def password_hashes():
    """Reuse fixture hashes without weakening the real password algorithm."""
    return {
        password: generate_password_hash(password)
        for password in (
            "TestPassword123!", "ConfirmedPass123!",
            "AdminPass123!", "UnconfirmedPass123!",
        )
    }


@pytest.fixture
def sample_user(app_context, password_hashes):
    """Create a sample user for testing."""
    user = User(
        email="test@example.com",
        full_name="Test User",
        cpf="123.456.789-01",
        password_hash=password_hashes["TestPassword123!"],
        is_confirmed=True,
        is_cvs_member=False,
        is_admin=False
    )
    db.session.add(user)
    db.session.commit()
    return user

@pytest.fixture
def confirmed_user(app_context, password_hashes):
    """Create a confirmed user for testing login flows."""
    user = User(
        email="confirmed@example.com",
        full_name="Confirmed User",
        cpf="987.654.321-00",
        password_hash=password_hashes["ConfirmedPass123!"],
        is_confirmed=True,
        is_cvs_member=True,
        is_admin=False
    )
    db.session.add(user)
    db.session.commit()
    return user

@pytest.fixture
def admin_user(app_context, password_hashes):
    """Create an admin user for testing admin functionality."""
    user = User(
        email="admin@example.com",
        full_name="Admin User",
        cpf="111.222.333-44",
        password_hash=password_hashes["AdminPass123!"],
        is_confirmed=True,
        is_cvs_member=True,
        is_admin=True
    )
    db.session.add(user)
    db.session.commit()
    return user

@pytest.fixture
def unconfirmed_user(app_context, password_hashes):
    """Create an unconfirmed user for testing email confirmation."""
    user = User(
        email="unconfirmed@example.com",
        full_name="Unconfirmed User",
        cpf="555.666.777-88",
        password_hash=password_hashes["UnconfirmedPass123!"],
        is_confirmed=False,
        is_cvs_member=False,
        is_admin=False
    )
    db.session.add(user)
    db.session.commit()
    return user

@pytest.fixture
def sample_patient(app_context, confirmed_user):
    """Create a sample patient for testing."""
    patient = Patient(
        name="Maria Santos",
        email="patient@example.com",
        professional_id=confirmed_user.id
    )
    db.session.add(patient)
    db.session.commit()
    return patient

@pytest.fixture
def sample_form_result(app_context, confirmed_user):
    """Create a sample form result for testing."""
    form_data = {
        "responses": [1, 2, 3, 4, 5],
        "form_name": "form1"
    }

    result_data = {
        "score": 15,
        "category": "Normal",
        "recommendations": ["Continue monitoring"]
    }

    form_result = FormResult(
        user_identifier="test-user-123",
        form_name="form1",
        professional_id=str(confirmed_user.id),
        form_data=json.dumps(form_data),
        result_data=json.dumps(result_data),
        submission_status="completed",
        created_at=datetime.utcnow()
    )
    db.session.add(form_result)
    db.session.commit()
    return form_result

@pytest.fixture
def authenticated_client(client, confirmed_user):
    """Client with authenticated session."""
    with client.session_transaction() as session:
        session['user_email'] = confirmed_user.email
        session['user_id'] = confirmed_user.id
        session['is_cvs_member'] = confirmed_user.is_cvs_member
        session['is_admin'] = confirmed_user.is_admin
        session['full_name'] = confirmed_user.full_name
    return client

@pytest.fixture
def admin_client(client, admin_user):
    """Client with admin session."""
    with client.session_transaction() as session:
        session['user_email'] = admin_user.email
        session['user_id'] = admin_user.id
        session['is_cvs_member'] = admin_user.is_cvs_member
        session['is_admin'] = admin_user.is_admin
        session['full_name'] = admin_user.full_name
    return client
