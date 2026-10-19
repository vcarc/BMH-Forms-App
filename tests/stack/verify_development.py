"""Smoke-check a fresh DEVELOPMENT stack; never point this at production.

Run from a browser-tools container on the development Compose network with
BMH_VERIFY_DEVELOPMENT=1. Requires the unchanged .env.example and seed-dev data.
"""

import os
import time

from playwright.sync_api import expect, sync_playwright


def main():
    if os.environ.get("BMH_VERIFY_DEVELOPMENT") != "1":
        raise SystemExit("Set BMH_VERIFY_DEVELOPMENT=1 for a disposable local stack")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(
            base_url="https://nginx", ignore_https_errors=True
        )
        page = context.new_page()
        assert context.request.get("/health").ok
        response = page.goto("/login")
        assert response.ok
        assert page.locator('input[name="csrf_token"]').input_value()
        assert page.locator('script[src*="recaptcha"]').count() == 0
        css = page.locator('link[href*="output.css"]').first.get_attribute("href")
        assert css and context.request.get(css).ok
        page.locator("#email").fill("admin@example.test")
        page.locator("#password").fill("LocalDev123!")
        page.locator("#submitBtn").click()
        page.wait_for_url("**/home/")
        print(
            "PASS: HTTPS, CSS, CSRF, development CAPTCHA substitute and seeded admin login"
        )
        registration = browser.new_context(
            base_url="https://nginx", ignore_https_errors=True
        )
        register_page = registration.new_page()
        register_page.goto("/criar-conta")
        register_page.locator("#cpf").fill("11144477735")
        register_page.locator("#btn-step1").click()
        expect(register_page.locator("#step2")).to_be_visible()
        expect(register_page.locator("#full-name")).to_have_value(
            "Local Registration User"
        )
        print("PASS: registration recognizes the seeded membership")
        anonymous = browser.new_context(
            base_url="https://nginx", ignore_https_errors=True
        )
        reset = anonymous.new_page()
        reset.goto("/esqueci-senha")
        reset.locator("#email").fill("admin@example.test")
        reset.locator("#submitBtn").click()
        deadline = time.monotonic() + 30
        message = None
        while time.monotonic() < deadline:
            messages = context.request.get(
                "http://mailpit:8025/api/v1/messages"
            ).json()["messages"]
            message = next(
                (
                    m
                    for m in messages
                    if any(r["Address"] == "admin@example.test" for r in m["To"])
                ),
                None,
            )
            if message:
                break
            time.sleep(0.5)
        assert message, "Password-reset email was not captured in Mailpit"
        detail = context.request.get(
            f'http://mailpit:8025/api/v1/message/{message["ID"]}'
        ).json()
        assert "/reset-password/" in detail["HTML"]
        print(
            "PASS: actual password-reset email captured by Mailpit using dummy SMTP credentials"
        )
        browser.close()


if __name__ == "__main__":
    main()
