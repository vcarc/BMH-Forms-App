#!/usr/bin/env python3
"""Read-only acceptance checks against a deployed staging release.

Authenticated patient/form journeys run in the disposable verifier stack. This
checks the real DNS, trusted TLS, release, access gates and browser asset path.
"""
import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.support.artifacts import reset_artifacts


def accept(url, revision, output):
    from playwright.sync_api import expect, sync_playwright
    target = urlsplit(url)
    if (target.scheme != 'https' or target.path not in ('', '/') or target.query
            or target.fragment or target.username or target.password
            or not target.hostname or not re.fullmatch(r'[0-9a-f]{40}', revision)):
        raise ValueError('Use a staging HTTPS origin and a full commit revision.')
    reset_artifacts(output)
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(base_url=url, ignore_https_errors=False,
                                      viewport={'width': 1365, 'height': 900})
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        succeeded = False
        try:
            response = page.goto('/login', wait_until='load', timeout=30000)
            assert response.status == 200, 'Login did not return 200'
            assert response.headers.get('x-bmh-release') == revision, 'Wrong deployed release'
            expect(page.locator('#email')).to_be_visible()
            expect(page.locator('#password')).to_be_visible()
            expect(page.locator('#submitBtn')).to_be_enabled()
            assert page.locator('[name="csrf_token"]').input_value(), 'Missing CSRF protection'
            page.locator('.password-toggle-btn').click()
            expect(page.locator('#password')).to_have_attribute('type', 'text')
            page.locator('.password-toggle-btn').click()
            expect(page.locator('#password')).to_have_attribute('type', 'password')
            # Check every same-origin stylesheet/script, including versioned URLs.
            assets = page.locator('link[rel="stylesheet"],script[src]').evaluate_all(
                '(nodes) => nodes.map(n => n.href || n.src)')
            own = [asset for asset in assets if urlsplit(asset).netloc == target.netloc]
            assert own, 'No application assets loaded'
            for asset in own:
                result = context.request.get(asset)
                assert result.status == 200 and result.body(), 'An application asset is unavailable'
            health = context.request.get('/health')
            # Deployment checks dependencies through the container's private health route.
            assert health.status == 404, 'Internal health endpoint is publicly exposed'
            protected = context.request.get('/dashboard/', max_redirects=0)
            assert protected.status == 302 and '/login' in protected.headers.get('location', ''), 'Authentication gate failed'
            assert not errors, 'Uncaught browser errors'
            succeeded = True
        finally:
            if not succeeded:
                page.screenshot(path=str(output / 'failure.png'), full_page=True)
                context.tracing.stop(path=str(output / 'trace.zip'))
            else:
                context.tracing.stop()
            context.close()
            browser.close()
    (output / 'acceptance.json').write_text(json.dumps(dict(revision=revision,
        trusted_https=True, release=True, login=True, csrf=True, assets=True,
        health_private=True, authentication_gate=True), indent=2) + '\n')
    print('Staging HTTPS, release, access gates and browser smoke checks passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--output', type=Path, default=Path('test-artifacts/staging'))
    args = parser.parse_args()
    accept(args.url, args.revision, args.output)
