# SPDX-License-Identifier: LGPL-3.0-or-later
"""The browser half of tools/e2e_person_sign_in.sh: an administrator signs
in with their own Pantalytics Account from Preferences, tab Pantalytics,
and never leaves the page (docs/plans/per-person-sign-in.md).

1. The first press pairs this Odoo (the stub's approval page, in this tab).
2. The second opens the approval page in a popup; Sign in there; the popup
   closes by itself and the row shows the name with a check mark, on the
   same page.
3. Signed out, with popups blocked: the approval page opens in this tab and
   the way back lands on Preferences, signed in.

Every step is timed and leaves a screenshot.

    python3 person_sign_in.py --odoo http://localhost:8069 --shots DIR
"""

import argparse
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

WIDTH, HEIGHT = 1280, 800
ROW = ".o_pan_apps_account"
CHECK = ".o_pan_apps_signed_in_check"


class Run:
    def __init__(self, page, shots):
        self.page, self.shots, self.n = page, Path(shots), 0
        self.results, self.console = [], []
        page.on(
            "console",
            lambda m: m.type == "error" and self.console.append(m.text[:300]),
        )
        page.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"[:300]))

    def shot(self, name, page=None):
        self.n += 1
        path = self.shots / f"{self.n:02d}-{name}.png"
        (page or self.page).screenshot(path=str(path))
        return path.name

    def step(self, name, func):
        print(f"-- {name}", flush=True)
        start = time.monotonic()
        try:
            note, ok = func() or "", True
        except Exception as error:  # noqa: BLE001 - the report says it
            note = f"{type(error).__name__}: {str(error).splitlines()[0][:300]}"
            ok = False
            try:
                self.shot("FAILED-" + re.sub(r"\W+", "-", name.lower())[:40])
            except Exception:  # noqa: BLE001
                pass
        took = time.monotonic() - start
        self.results.append((ok, name, took, note))
        print(f"   {'pass' if ok else 'FAIL'} {took:6.1f}s {note}", flush=True)
        return ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--odoo", required=True)
    parser.add_argument("--shots", required=True)
    parser.add_argument("--chromium", default="")
    args = parser.parse_args()
    base = args.odoo.rstrip("/")
    Path(args.shots).mkdir(parents=True, exist_ok=True)

    with sync_playwright() as pw:
        launch = {"executable_path": args.chromium} if args.chromium else {}
        browser = pw.chromium.launch(**launch)
        context = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT})
        page = context.new_page()
        run = Run(page, args.shots)

        def open_tab():
            page.goto(f"{base}/odoo", wait_until="domcontentloaded")
            page.wait_for_selector(".o_main_navbar", timeout=60000)
            page.click(".o_user_menu button, .o_user_menu .dropdown-toggle")
            page.click('.o-dropdown--menu .dropdown-item:has-text("Preferences")')
            page.click('.o_notebook .nav-link:has-text("Pantalytics")')
            page.wait_for_selector(f"{ROW}:visible", timeout=30000)

        def row_text():
            return " ".join(page.inner_text(f"{ROW}:visible").split())

        def login():
            page.goto(f"{base}/web/login", wait_until="domcontentloaded")
            page.fill("input[name=login]", "admin")
            page.fill("input[name=password]", "admin")
            page.click("button[type=submit]")
            page.wait_for_selector(".o_main_navbar", timeout=60000)
            return run.shot("logged-in")

        def pair():
            open_tab()
            page.click(f"{ROW}:visible")
            page.wait_for_selector("#approve", timeout=60000)
            page.click("#approve")
            page.wait_for_url(f"{base}/**", timeout=60000)
            page.wait_for_selector(".o_main_navbar", timeout=60000)
            open_tab()
            text = row_text()
            if "Not Signed In" not in text:
                raise AssertionError(f"after pairing the row says {text!r}")
            return f"{run.shot('paired-not-signed-in')}: {text!r}"

        def sign_in_popup():
            open_tab()
            run.console.clear()  # the stub's pages have no favicon: not ours
            before = page.url
            pressed = time.monotonic()
            with page.expect_popup(timeout=30000) as waiting:
                page.click(f"{ROW}:visible")
            popup = waiting.value
            popup.wait_for_selector("#sign-in", timeout=30000)
            run.shot("popup-over-preferences")
            run.shot("popup", page=popup)
            popup.click("#sign-in")
            popup.wait_for_event("close", timeout=30000)
            closed_after = time.monotonic() - pressed
            page.wait_for_selector(f"{CHECK}:visible", timeout=30000)
            took = time.monotonic() - pressed
            text = row_text()
            if "Ann Example" not in text:
                raise AssertionError(f"signed in, the row says {text!r}")
            if page.url != before:
                raise AssertionError(f"the page moved: {before} -> {page.url}")
            if run.console:
                raise AssertionError(f"browser console errors: {run.console}")
            return (
                f"{run.shot('signed-in-check')}: {text!r}; popup closed after "
                f"{closed_after:.1f}s, check mark after {took:.1f}s; same page {page.url}"
            )

        def sign_out():
            open_tab()
            page.click(f"{ROW}:visible button.o_pan_apps_sign_out")
            page.wait_for_selector(
                f'{ROW}:visible:has-text("Not Signed In")', timeout=30000
            )
            return run.shot("signed-out")

        def sign_in_blocked():
            """A browser that blocks the popup: window.open answers null,
            from before Odoo loads (Odoo keeps its own reference to it)."""
            nonlocal page
            blocked = browser.new_context(
                viewport={"width": WIDTH, "height": HEIGHT},
                storage_state=context.storage_state(),
            )
            blocked.add_init_script("window.open = () => null;")
            page = run.page = blocked.new_page()
            open_tab()
            page.click(f"{ROW}:visible")
            page.wait_for_selector("#sign-in", timeout=30000)
            run.shot("blocked-popup-approval-in-this-tab")
            page.click("#sign-in")
            page.wait_for_url(f"{base}/**", timeout=60000)
            page.wait_for_selector(".o_main_navbar", timeout=60000)
            open_tab()
            page.wait_for_selector(f"{CHECK}:visible", timeout=30000)
            return f"{run.shot('blocked-popup-signed-in')}: {row_text()!r}"

        steps = [
            ("Log in as admin", login),
            ("First press pairs this Odoo", pair),
            ("Sign in in a popup, the page stays", sign_in_popup),
            ("Sign out", sign_out),
            ("Popup blocked: this tab, back on Preferences", sign_in_blocked),
        ]
        ok = True
        for name, func in steps:
            if not run.step(name, func):
                ok = False
                break
        browser.close()

    print("\n== person sign-in e2e ==")
    for passed, name, took, note in run.results:
        print(f"  {'pass' if passed else 'FAIL'} {took:6.1f}s {name}: {note}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
