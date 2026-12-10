"""The production Nginx rules must name things that exist, and every proxied request must carry the address Nginx saw, never one the client wrote."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONFIG = (ROOT / 'nginx' / 'prod' / 'templates' / 'default.conf.template').read_text()
EXPECTED = ('Host $host', 'X-Real-IP $remote_addr', 'X-Forwarded-For $remote_addr', 'X-Forwarded-Proto $scheme')


def block(text, start):
    """The text between the braces that open at `start` (the index of the opening brace) and close with it."""
    depth = 0
    for index in range(start, len(text)):
        depth += {'{': 1, '}': -1}.get(text[index], 0)
        if depth == 0:
            return text[start + 1:index]
    raise AssertionError('unbalanced braces')


def locations():
    """(modifier, path, body) of every location inside the HTTPS server."""
    server = block(CONFIG, CONFIG.rindex('{', 0, CONFIG.index('listen 443 ssl;')))
    found = []
    for match in re.finditer(r'^\s*location\s+(?:(=|~\*?|\^~)\s+)?(\S+)\s*\{', server, re.M):
        found.append((match.group(1) or '', match.group(2), block(server, match.end() - 1)))
    return server, found


def test_every_rate_limit_zone_is_used_and_every_limit_names_a_zone():
    zones = re.findall(r'limit_req_zone\s+\S+\s+zone=(\w+):', CONFIG)
    used = re.findall(r'limit_req\s+zone=(\w+)', CONFIG)
    assert sorted(zones) == sorted(set(zones)), 'a zone is defined twice'
    assert set(zones) == set(used), f'defined but unused: {set(zones) - set(used)}; used but undefined: {set(used) - set(zones)}'


def test_every_proxied_location_sends_the_address_nginx_saw():
    server, found = locations()
    server_level = [line.strip() for line in re.findall(r'^\s*proxy_set_header\s+(.+?);', re.split(r'^\s*location\s', server, maxsplit=1, flags=re.M)[0], re.M)]
    proxied = [(path, body) for _, path, body in found if 'proxy_pass' in body]
    assert len(proxied) >= 5
    for path, body in proxied:
        own = [line.strip() for line in re.findall(r'^\s*proxy_set_header\s+(.+?);', body, re.M)]
        # A location with any proxy_set_header of its own inherits none of the server's.
        effective = own if own else server_level
        for header in EXPECTED:
            assert header in effective, f'location {path} would pass the client\'s own {header.split()[0]}'
