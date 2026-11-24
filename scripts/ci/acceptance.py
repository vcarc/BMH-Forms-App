#!/usr/bin/env python3
"""Read-only deploy checks against a release that was just deployed to a server.

Authenticated patient/form journeys run in the disposable verifier stack. This only checks the deploy: the running release,
HTTPS, the browser asset path, the private health route, the login gate and CSRF protection.

Usage: acceptance.py --url https://<domain> --revision <40-character commit> --address <server address> --trusted-https true|false
  --address        Chromium always connects to this address for the URL's hostname (MAP <hostname> <address>), for every environment,
                   so the check never depends on public DNS.
  --trusted-https  true: the certificate must be trusted. false: the placeholder certificate of a server without a domain is accepted
                   and the results record trusted_https: false.
Writes the screenshots, the trace and acceptance.json to $RUNNER_TEMP/acceptance (a temporary folder when RUNNER_TEMP is not set).
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit


def parse_true_false(value):
    if value not in ('true', 'false'):
        raise argparse.ArgumentTypeError('use true or false')
    return value == 'true'


def parse_address(value):
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        raise argparse.ArgumentTypeError('use the server IP address')


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--url', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--address', required=True, type=parse_address)
    parser.add_argument('--trusted-https', required=True, type=parse_true_false)
    return parser.parse_args(argv)


def host_resolver_rule(hostname, address):
    return f'MAP {hostname} {address}'


def output_directory(environ):
    base = environ.get('RUNNER_TEMP') or tempfile.mkdtemp(prefix='bmh-')
    path = Path(base) / 'acceptance'
    path.mkdir(parents=True, exist_ok=True)
    return path


def check_target(url, revision):
    target = urlsplit(url)
    if (target.scheme != 'https' or target.path not in ('', '/') or target.query
            or target.fragment or target.username or target.password
            or not target.hostname or not re.fullmatch(r'[0-9a-f]{40}', revision)):
        raise ValueError('Use an HTTPS origin and a full commit revision.')
    return target


def best_effort(action, **kwargs):
    try:
        action(**kwargs)
    except Exception as error:
        print(f'::warning::Cleanup step failed: {error}', file=sys.stderr)


def accept(url, revision, address, trusted_https, output):
    from playwright.sync_api import expect, sync_playwright
    target = check_target(url, revision)
    errors = []

    def fetch(page, path):
        # From the page, so it uses Chromium's address mapping and certificate handling.
        return page.evaluate("""async (path) => {
            const response = await fetch(path, {cache: 'no-store'});
            return {status: response.status, size: (await response.arrayBuffer()).byteLength};
        }""", path)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=[f'--host-resolver-rules={host_resolver_rule(target.hostname, address)}'])
        context = browser.new_context(base_url=url, ignore_https_errors=not trusted_https,
                                      viewport={'width': 1365, 'height': 900})
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        succeeded = False
        try:
            response = page.goto('/login', wait_until='load', timeout=30000)
            if response.status != 200:
                raise AssertionError('Login did not return 200')
            if response.headers.get('x-bmh-release') != revision:
                raise AssertionError('Wrong deployed release')
            expect(page.locator('input[type="password"]')).to_be_visible()
            if not page.locator('[name="csrf_token"]').input_value():
                raise AssertionError('Missing CSRF protection')
            # Check every same-origin stylesheet/script, including versioned URLs.
            assets = page.locator('link[rel="stylesheet"],script[src]').evaluate_all(
                '(nodes) => nodes.map(n => n.href || n.src)')
            own = [asset for asset in assets if urlsplit(asset).netloc == target.netloc]
            if not own:
                raise AssertionError('No application assets loaded')
            for asset in own:
                result = fetch(page, asset)
                if not (result['status'] == 200 and result['size']):
                    raise AssertionError('An application asset is unavailable')
            # Deployment checks dependencies through the container's private health route.
            if fetch(page, '/health')['status'] != 404:
                raise AssertionError('Internal health endpoint is publicly exposed')
            page.goto('/dashboard/', wait_until='load', timeout=30000)
            if urlsplit(page.url).path != '/login':
                raise AssertionError('Authentication gate failed')
            if errors:
                raise AssertionError('Uncaught browser errors')
            succeeded = True
        finally:
            # Cleanup must never replace the original error, and the trace is saved even when the screenshot fails.
            if not succeeded:
                best_effort(page.screenshot, path=str(output / 'failure.png'), full_page=True)
                best_effort(context.tracing.stop, path=str(output / 'trace.zip'))
            else:
                best_effort(context.tracing.stop)
            best_effort(context.close)
            best_effort(browser.close)
    (output / 'acceptance.json').write_text(json.dumps(dict(revision=revision,
        trusted_https=trusted_https, release=True, login=True, csrf=True, assets=True,
        health_private=True, authentication_gate=True), indent=2) + '\n')
    print('HTTPS, release, access gates and browser smoke checks passed.')


def main(argv, environ):
    args = parse_args(argv)
    accept(args.url, args.revision, args.address, args.trusted_https, output_directory(environ))


if __name__ == '__main__':
    main(sys.argv[1:], os.environ)
