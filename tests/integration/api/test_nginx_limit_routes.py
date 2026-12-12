"""Every location Nginx limits must be a route the application really serves: a limit on a path nobody visits protects nothing (the old /auth/login did not)."""
import re
from pathlib import Path

CONFIG = (Path(__file__).resolve().parents[3] / 'nginx' / 'prod' / 'templates' / 'default.conf.template').read_text()


def test_every_rate_limited_location_matches_a_route_of_the_application(app):
    rules = [rule.rule for rule in app.url_map.iter_rules()]
    limited = [(m.group(1) or '', m.group(2)) for m in re.finditer(r'^\s*location\s+(?:(=|~\*?|\^~)\s+)?(\S+)\s*\{[^{}]*limit_req\s', CONFIG, re.M)]
    assert limited, 'the limited locations were not found'
    for modifier, path in limited:
        if modifier.startswith('~'):
            matching = [rule for rule in rules if re.search(path, rule)]
        elif modifier == '=':
            matching = [rule for rule in rules if rule == path]
        else:
            matching = [rule for rule in rules if rule.startswith(path)]
        assert matching, f'location {modifier} {path} limits requests, but the application has no such route'


def test_the_limits_are_per_address_and_refuse_excess_at_once():
    """Pages: 300 a minute, burst 100, for professionals sharing a clinic's address; /admin/: 30 a minute, burst 10; no login-only limit."""
    zones = dict(re.findall(r'limit_req_zone \$binary_remote_addr zone=(\w+):10m rate=(\d+r/m);', CONFIG))
    assert zones == {'api': '30r/m', 'general': '300r/m'}
    assert sorted(re.findall(r'limit_req zone=(\w+ burst=\d+) nodelay;', CONFIG)) == ['api burst=10'] * 2 + ['general burst=100']
    assert 'limit_req_status 429;' in CONFIG
