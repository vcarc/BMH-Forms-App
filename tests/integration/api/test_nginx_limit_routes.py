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
