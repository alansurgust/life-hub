"""
Standalone Playwright E2E smoke test for Life Hub OS v3.0.0 (#50).

Usage:
  py -m tests.e2e_playwright_smoke --url http://127.0.0.1:8000
Gracefully exits 0 with a notice if `playwright` is not installed.
"""
from __future__ import annotations

import argparse
import sys


def run_smoke(base_url: str, strict: bool = False) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        msg = "Playwright not installed (pip install playwright)."
        if strict:
            print(f"[FAIL] {msg}")
            return 1
        print(f"{msg} — skipping live browser smoke.")
        return 0

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:
            if "Executable doesn't exist" in str(exc) or "playwright install" in str(exc):
                msg = "Playwright Chromium binary not installed (playwright install chromium)."
                if strict:
                    print(f"[FAIL] {msg}")
                    return 1
                print(f"{msg} — skipping live browser smoke.")
                return 0
            raise
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))

        page.goto(base_url, wait_until="networkidle", timeout=20000)
        assert page.locator("#pageTitle").is_visible(), "Missing #pageTitle"
        assert page.locator("#aiChatToggleBtn").is_visible(), "Missing #aiChatToggleBtn"

        # Verify tab switch & Spotlight Ctrl+K
        page.locator("#navTabFinance").click()
        page.wait_for_timeout(300)
        assert "Finance" in (page.locator("#pageTitle").text_content() or "")

        page.keyboard.press("Control+k")
        assert page.locator("#scCommandOverlay").is_visible(), "Spotlight overlay did not open via Ctrl+K"
        page.keyboard.press("Escape")
        assert page.locator("#scCommandOverlay").is_hidden(), "Escape did not close Spotlight"

        # Verify AI drawer toggle & mobile 5-slot nav
        page.locator("#aiChatToggleBtn").click()
        assert page.locator("#aiChatDrawer").is_visible(), "AI drawer failed to open"
        page.keyboard.press("Escape")

        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#mobileNav_more").click()
        assert page.locator("#mobileMoreNavSheet").is_visible(), "Mobile More sheet invisible"

        browser.close()
        if errors:
            raise AssertionError(f"Browser page errors: {errors}")

    print(f"Playwright E2E Smoke PASSED on {base_url}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--strict", action="store_true", help="Fail with exit code 1 if Playwright/Chromium is unavailable")
    args = parser.parse_args()
    sys.exit(run_smoke(args.url, strict=args.strict))
