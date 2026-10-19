"""Production rehearsal smoke check; synthetic admin and disposable network only."""

import os

from playwright.sync_api import sync_playwright


def main():
    if os.environ.get("BMH_VERIFY_PRODUCTION_REHEARSAL") != "1":
        raise SystemExit("Requires BMH_VERIFY_PRODUCTION_REHEARSAL=1")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            base_url="https://nginx", ignore_https_errors=True
        )
        page = context.new_page()
        # This rehearsal uses synthetic Google keys; block external resources.
        page.route(
            "**/*",
            lambda route: (
                route.continue_()
                if route.request.url.startswith("https://nginx/")
                else route.abort()
            ),
        )
        assert context.request.get("/health").status == 404
        assert context.request.get("/login").ok
        page.goto("/login")
        assert page.locator('input[name="csrf_token"]').input_value()
        page.locator("#email").fill("rehearsal-admin@example.test")
        page.locator("#password").fill("SyntheticAdminPass123!")
        page.locator("#submitBtn").click()
        page.wait_for_url("**/home/")
        cookies = context.cookies()
        assert any(
            c["name"] == "session" and c["secure"] and c["httpOnly"] for c in cookies
        )
        css = page.locator('link[href*="output.css"]').first.get_attribute("href")
        assert css and context.request.get(css).ok
        # Forged requests must still be rejected by production CSRF protection.
        response = context.request.post("/verificar-cpf", form={"cpf": "11144477735"})
        assert response.status == 400
        print(
            "PASS: production HTTPS health, manually created admin login, CSS, secure session cookies and CSRF enforcement"
        )
        browser.close()


if __name__ == "__main__":
    main()
