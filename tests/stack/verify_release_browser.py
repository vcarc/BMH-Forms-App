"""Browser continuity across isolated releases, coordinated through /control.

Synthetic users/forms and a private Docker network only. A rehearsal controller
writes target release IDs after cutover and waits for each verified response.
"""
import os
from pathlib import Path
import time
from playwright.sync_api import expect, sync_playwright


def main():
    if os.getenv('BMH_VERIFY_PRODUCTION_REHEARSAL') != '1':
        raise SystemExit('Disposable production rehearsal required')
    initial, *targets = os.getenv('BMH_RELEASE_SEQUENCE', 'r12,r13,r12,r14').split(',')
    control = Path('/control')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        def context():
            result = browser.new_context(base_url='https://nginx', ignore_https_errors=True)
            result.route('**/*', lambda route: route.continue_() if route.request.url.startswith('https://nginx/') else route.abort())
            return result
        professional = context()
        page = professional.new_page()
        page.goto('/login')
        page.locator('#email').fill('rehearsal-admin@example.test')
        page.locator('#password').fill('SyntheticAdminPass123!')
        page.locator('#submitBtn').click()
        page.wait_for_url('**/home/')
        original_css = page.locator('link[href*="output.css"]').first.get_attribute('href')
        assert f'/releases/{initial}/' in original_css
        patient = context()
        form = patient.new_page()
        link = '/form1/?token=synthetic-release-form&prof=1'
        form.goto(link)
        form.locator('#start-button').click()
        form.locator('input[name="answer"][value="3"]').check()
        form.locator('#next-button').click()
        expect(form.locator('#current-question')).to_have_value('2')
        (control/'ready').write_text('ready')
        for index, target in enumerate(targets):
            deadline = time.monotonic() + 900
            while not ((control/'target').exists() and (control/'target').read_text() == target):
                assert time.monotonic() < deadline, f'Controller timeout: {target}'
                time.sleep(.25)
            response = page.goto('/home/')
            assert response.headers['x-bmh-release'] == target
            assert page.url.endswith('/home/')
            assert professional.request.get(original_css).status == 200
            form.locator('input[name="answer"][value="3"]').check()
            form.locator('#next-button').click()
            expect(form.locator('#current-question')).to_have_value(str(index+3))
            form.goto('/login')
            form.goto(link)
            expect(form.locator('#current-question')).to_have_value(str(index+2))
            expect(form.locator('input[name="answer"][value="3"]')).to_be_checked()
            with form.expect_response(lambda response: '/save-answer' in response.url and response.request.method == 'POST') as saved:
                form.locator('#next-button').click()
            assert saved.value.ok
            expect(form.locator('#current-question')).to_have_value(str(index+3))
            print(f'PASS {target}: session, retained CSS, open form POST and draft recovery', flush=True)
            (control/'verified').write_text(target)
        cookie = next(c for c in professional.cookies() if c['name']=='session')
        assert cookie['secure'] and cookie['httpOnly']
        browser.close()


if __name__ == '__main__':
    main()
