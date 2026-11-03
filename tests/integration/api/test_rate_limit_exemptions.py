"""Internal endpoints must never be rate limited, even if an application-wide default is added later."""
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

# A fresh interpreter keeps the temporary default limit out of the shared limiter used by other tests.
SCRIPT = textwrap.dedent("""
    import json, sys
    sys.path.insert(0, sys.argv[2])
    from app import create_app

    app = create_app({
        'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + sys.argv[1],
        'SECRET_KEY': 'test-secret-key', 'WTF_CSRF_ENABLED': False, 'SERVER_NAME': 'localhost.localdomain',
        'SESSION_TYPE': 'sqlalchemy', 'SESSION_SQLALCHEMY_TABLE': 'test_flask_sessions',
        'RATELIMIT_ENABLED': True, 'RATELIMIT_STORAGE_URI': 'memory://', 'RATELIMIT_DEFAULT': '3 per hour',
    })
    app.config['STATIC_FILE_VERSION'] = 'release-test'
    client = app.test_client()
    paths = {
        'error_page': '/errors/503',
        'release_asset': '/static/releases/release-test/js/pages/dashboard.js',
        'limited_control': '/',
    }
    paths.update({'health check ' + path: path for path in sys.argv[3:]})
    print(json.dumps({name: [client.get(path).status_code for _ in range(8)] for name, path in paths.items()}))
""")


def container_health_check_paths():
    """Every application path that Docker itself calls, so a new health endpoint is covered automatically."""
    compose = (ROOT / 'docker-compose.prod.yml').read_text()
    return sorted(set(re.findall(r'http://localhost:5000(/[A-Za-z0-9_./-]*)', compose)))


def test_health_error_pages_and_release_assets_ignore_an_application_wide_default(tmp_path):
    health_paths = container_health_check_paths()
    assert '/health' in health_paths
    result = subprocess.run([sys.executable, '-I', '-c', SCRIPT, str(tmp_path / 'limits.sqlite'), str(ROOT), *health_paths],
                            cwd=ROOT, env={'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'TMPDIR': str(tmp_path)},
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    statuses = json.loads(result.stdout.strip().splitlines()[-1])
    # The error page answers with the status it describes, so a rate limit would show up as 429.
    exempt = {name: 200 for name in statuses if name.startswith('health check ') or name == 'release_asset'}
    exempt['error_page'] = 503
    for name, expected in exempt.items():
        assert statuses[name] == [expected] * 8, (name, statuses)
    # The control route proves the temporary default really applied to routes that are not exempt.
    assert 429 not in statuses['limited_control'][:3]
    assert set(statuses['limited_control'][3:]) == {429}
