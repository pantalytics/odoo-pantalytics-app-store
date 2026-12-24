# SPDX-License-Identifier: LGPL-3.0-or-later
"""The browser half of tools/e2e_mail_pro_activate.sh: a person installs
Mail Pro from Odoo's Apps on an Odoo no provider of ours hosts.

Every step is what a person does on the screen: click, read, wait, and
reload when nothing seems to move. Each step is timed and leaves a
screenshot. A wait in which the screen says nothing about what is going
on is printed as a finding, with what the screen showed. Reads the
database only through the session's own JSON-RPC, to say what a screen
does not.

    python3 mail_pro_activate.py --odoo http://localhost:8069 --shots DIR
"""

import argparse
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

WIDTH, HEIGHT = 1440, 900
# How long a person keeps looking at an unchanged screen before reloading.
LOOK = 10


class Run:
    def __init__(self, page, base, shots):
        self.page, self.base, self.shots = page, base, Path(shots)
        self.results, self.findings, self.n = [], [], 0
        self.started = time.monotonic()
        self.console = []
        page.on(
            "console",
            lambda m: m.type == "error" and self.console.append(m.text[:300]),
        )
        page.on("pageerror", lambda e: self.console.append(f"pageerror: {e}"[:300]))

    # ---- reporting ------------------------------------------------------

    def shot(self, name):
        self.n += 1
        path = self.shots / f"{self.n:02d}-{name}.png"
        self.page.screenshot(path=str(path), full_page=False)
        return path.name

    def step(self, name, func):
        print(f"-- {name}", flush=True)
        start = time.monotonic()
        try:
            note = func() or ""
            ok = True
        except Exception as error:  # noqa: BLE001 - the report says it
            note, ok = (
                f"{type(error).__name__}: {str(error).splitlines()[0][:300]}",
                False,
            )
            try:
                self.shot("FAILED-" + re.sub(r"\W+", "-", name.lower())[:40])
            except Exception:  # noqa: BLE001
                pass
        took = time.monotonic() - start
        self.results.append((ok, name, took, note))
        print(f"   {'pass' if ok else 'FAIL'} {took:6.1f}s {note}", flush=True)
        return ok

    def finding(self, screen, shown, seconds, cause):
        self.findings.append(
            {
                "screen": screen,
                "shown": shown,
                "seconds": round(seconds),
                "cause": cause,
            }
        )
        print(f"   FINDING ({seconds:.0f}s on {screen}): {shown}", flush=True)

    # ---- the session's own RPC -----------------------------------------

    def rpc(self, model, method, args, kwargs=None):
        answer = self.page.request.post(
            f"{self.base}/web/dataset/call_kw/{model}/{method}",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": "call",
                    "params": {
                        "model": model,
                        "method": method,
                        "args": args,
                        "kwargs": kwargs or {},
                    },
                }
            ),
            headers={"Content-Type": "application/json"},
        ).json()
        if "error" in answer:
            raise RuntimeError(answer["error"]["data"]["message"])
        return answer["result"]

    def module(self, name="pan_mail_pro"):
        rows = self.rpc(
            "ir.module.module",
            "search_read",
            [[["name", "=", name]]],
            {
                "fields": [
                    "state",
                    "pan_store_state",
                    "pan_store_error",
                    "latest_version",
                ]
            },
        )
        return rows[0] if rows else {}

    def link(self):
        rows = self.rpc(
            "pan.apps.link", "search_read", [[]], {"fields": ["status", "last_error"]}
        )
        return rows[0] if rows else {}

    def visible_text(self, selector, limit=300):
        node = self.page.query_selector(selector)
        if not node or not node.is_visible():
            return ""
        return " ".join(node.inner_text().split())[:limit]

    def notifications(self):
        return [
            " ".join(n.inner_text().split())[:200]
            for n in self.page.query_selector_all(".o_notification")
            if n.is_visible()
        ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--odoo", required=True)
    parser.add_argument("--shots", required=True)
    parser.add_argument("--calls", default="")
    parser.add_argument("--login", default="admin")
    parser.add_argument("--password", default="admin")
    args = parser.parse_args()
    base = args.odoo.rstrip("/")
    Path(args.shots).mkdir(parents=True, exist_ok=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        run = Run(page, base, args.shots)
        # The catalog's name, then the manifest's once it is installed.
        card = '.o_kanban_record:has([title^="Mail Pro"])'
        form = ".o_module_form"
        state = {}

        def login():
            page.goto(f"{base}/web/login", wait_until="domcontentloaded")
            page.fill("input[name=login]", args.login)
            page.fill("input[name=password]", args.password)
            page.click("button[type=submit]")
            page.wait_for_selector(".o_main_navbar", timeout=60000)
            return run.shot("logged-in")

        def apps_filter():
            """Apps, then Filters > Pantalytics Apps in the search box.
            pan_apps reads the catalog at install; were it not there yet, a
            person reloads."""
            waited = time.monotonic()
            shown_first = None
            while True:
                page.goto(f"{base}/odoo/apps", wait_until="domcontentloaded")
                page.wait_for_selector(".o_kanban_renderer", timeout=60000)
                page.wait_for_timeout(1000)
                page.click(".o_searchview_dropdown_toggler")
                page.click(
                    '.o-dropdown--menu .o_menu_item:has-text("Pantalytics Apps")'
                )
                page.keyboard.press("Escape")
                page.wait_for_timeout(1500)
                if page.query_selector(card):
                    break
                if shown_first is None:
                    shown_first = run.shot("apps-no-mail-pro-yet")
                if time.monotonic() - waited > 240:
                    raise AssertionError(
                        "no Mail Pro under Pantalytics Apps after 240s"
                    )
                page.wait_for_timeout(LOOK * 1000)
            seconds = time.monotonic() - waited
            if seconds > 5:
                run.finding(
                    "Apps > Filters > Pantalytics Apps",
                    f"no Mail Pro card for {seconds:.0f}s; nothing says the store "
                    f"is being read ({shown_first})",
                    seconds,
                    "pan_apps/models/ir_module_module.py _cron_sync: the catalog is "
                    "read only by the 1-minute cron, not on opening Apps",
                )
            facets = run.visible_text(".o_searchview_facet", 100)
            return f"{run.shot('apps-pantalytics-filter')} (waited {seconds:.0f}s; search {facets})"

        def find_apps():
            """Find More Apps draws its page: a script that does not load on
            this Odoo leaves the action unknown."""
            page.goto(f"{base}/odoo/find-apps", wait_until="domcontentloaded")
            page.wait_for_selector(
                ".o_pan_store_search input.o_pan_store_query", timeout=30000
            )
            page.wait_for_selector(
                ".o_pan_store_message, .o_pan_store_result", timeout=30000
            )
            note = f"{run.shot('find-more-apps')} says {run.visible_text('.o_pan_store_message')}"
            if run.console:
                raise AssertionError(f"browser console errors: {run.console}")
            apps_filter()
            return note

        def activate():
            button = page.query_selector(
                f"{card} button[name=button_immediate_install]"
            )
            if not button or not button.is_visible():
                raise AssertionError(
                    f"no Activate on the Mail Pro card: {run.visible_text(card)}"
                )
            state["card_before"] = run.visible_text(card)
            button.click()
            page.wait_for_url(re.compile(r".*/approve\?code="), timeout=60000)
            page.wait_for_selector("#approve", timeout=30000)
            return f"{run.shot('approval-page')} at {page.url}"

        def approve():
            page.click("#approve")
            page.wait_for_url(f"{base}/**", timeout=60000)
            page.wait_for_selector(".o_main_navbar", timeout=60000)
            try:
                page.wait_for_selector(".o_notification", timeout=5000)
            except Exception:  # noqa: BLE001 - the check below says it
                pass
            state["landed"] = page.url
            state["landed_at"] = time.monotonic()
            link = run.link()
            if link.get("status") != "active":
                raise AssertionError(f"back in Odoo, pan_apps is {link}")
            note = run.notifications()
            shot = run.shot("back-in-odoo")
            if not any("Installing" in line for line in note):
                raise AssertionError(f"back in Odoo, no Installing notice: {note}")
            return f"{shot} landed on {page.url}; pan_apps {link['status']}; notifications {note}"

        def installed():
            """Mail Pro installs in the cron. A person watches what they landed
            on, the app's own page or its card, which says Installing, and
            does not reload: it has to turn into installed by itself
            (pan_apps' poll). The page says so with Uninstall."""
            start = state.get("landed_at", time.monotonic())
            screens, last = [], None
            on_db_installed = None
            installing_shot = None
            while True:
                mod = run.module()
                if page.query_selector(card):
                    text = run.visible_text(card)
                    done = "Installed" in text
                elif page.query_selector(form):
                    text = run.visible_text(form, 300)
                    done = "Uninstall" in text
                    if "Activate" in text:
                        raise AssertionError(
                            f"the app's page offers Activate while it installs: {text}"
                        )
                else:
                    done = False
                    text = f"[no Mail Pro card on {page.url}] " + run.visible_text(
                        ".o_content", 160
                    )
                if text and text != last:
                    screens.append(
                        (round(time.monotonic() - start), text, mod.get("state"))
                    )
                    last = text
                if not installing_shot and "Installing" in text:
                    installing_shot = run.shot("card-installing")
                if mod.get("state") == "installed":
                    if on_db_installed is None:
                        on_db_installed = time.monotonic() - start
                    # Installed, and no line left over from the wait.
                    if done and "again on its own" not in text:
                        break
                    if time.monotonic() - start - on_db_installed > 20:
                        raise AssertionError(
                            f"installed for 20s, the card still says: {text}"
                        )
                if mod.get("pan_store_state") == "failed":
                    raise AssertionError(
                        f"install failed: {mod.get('pan_store_error')}"
                    )
                if time.monotonic() - start > 600:
                    raise AssertionError(f"not installed after 600s: {mod}")
                page.wait_for_timeout(1000)
            seconds = time.monotonic() - start
            state["install_seconds"] = seconds
            state["screens"] = screens
            print("   what the screen showed while installing:")
            for at, text, db_state in screens:
                print(f"     +{at}s [{db_state}] {text}")
            return (
                f"{run.shot('mail-pro-installed')} installed after "
                f"{on_db_installed:.0f}s, the card said so after {seconds:.0f}s "
                f"without a reload; {run.module().get('latest_version')}"
            )

        def settings_card():
            page.goto(f"{base}/odoo/settings", wait_until="domcontentloaded")
            page.wait_for_selector("a.tab[data-key=pan_mail_pro]", timeout=60000)
            page.click("a.tab[data-key=pan_mail_pro]")
            page.wait_for_selector(".o_mailpro_setup .o_mailpro_row", timeout=60000)
            page.wait_for_timeout(1000)
            rows = rows_now()
            state["first_rows"] = rows
            return f"{run.shot('settings-mail-pro')} rows {rows}"

        def rows_now():
            out = []
            for row in page.query_selector_all(".o_mailpro_setup .o_mailpro_row"):
                if row.is_visible():
                    label = row.query_selector(".o_mailpro_row_label")
                    value = row.query_selector(".o_mailpro_row_value")
                    out.append(
                        (
                            row.get_attribute("data-key"),
                            " ".join(label.inner_text().split()) if label else "",
                            " ".join(value.inner_text().split()) if value else "",
                        )
                    )
            return out

        def provider_row():
            start = time.monotonic()
            first = rows_now()

            def landed():
                lic = run.rpc(
                    "pan.mail.license", "search_read", [[]], {"fields": ["status"]}
                )
                return (
                    lic
                    and lic[0]["status"] == "active"
                    and any(key == "provider" for key, *_ in rows_now())
                )

            while not landed():
                if time.monotonic() - start > 300:
                    raise AssertionError(
                        f"no Email Provider row after 300s: {rows_now()}"
                    )
                page.wait_for_timeout(LOOK * 1000)
                page.reload(wait_until="domcontentloaded")
                page.wait_for_selector("a.tab[data-key=pan_mail_pro]", timeout=60000)
                page.click("a.tab[data-key=pan_mail_pro]")
                page.wait_for_selector(".o_mailpro_setup .o_mailpro_row", timeout=60000)
                page.wait_for_timeout(1000)
            seconds = time.monotonic() - start
            if seconds > 5:
                run.finding(
                    "Settings > Mail Pro",
                    f"card shows {first} for {seconds:.0f}s before the Email "
                    "Provider row appears",
                    seconds,
                    "pan_mail_pro/models/pan_mail_license.py _retry_if_stuck (fetch cron, "
                    "1 min): the mail_pro section rides the next pan_apps heartbeat",
                )
            lic = run.rpc(
                "pan.mail.license",
                "search_read",
                [[]],
                {"fields": ["status", "plan", "valid_until", "last_error"]},
            )
            return f"{run.shot('settings-email-provider')} after {seconds:.0f}s; rows {rows_now()}; license {lic}"

        ok = run.step("Log in as admin", login)
        ok = ok and run.step(
            "Apps > Filters > Pantalytics Apps shows Mail Pro", apps_filter
        )
        ok = ok and run.step("Find More Apps opens, no console errors", find_apps)
        ok = ok and run.step("Activate on Mail Pro opens the approval page", activate)
        ok = ok and run.step("Approve: back in Odoo, connected", approve)
        ok = ok and run.step("Mail Pro downloaded and installed", installed)
        ok = ok and run.step("Settings > Mail Pro shows the card", settings_card)
        ok = ok and run.step(
            "The Email Provider row appears (entitlement landed)", provider_row
        )
        browser.close()

    total = time.monotonic() - run.started
    print("\n== e2e: Mail Pro from Apps ==")
    for good, name, took, note in run.results:
        print(f"  {'pass' if good else 'FAIL'} {took:6.1f}s  {name}")
    print(f"  total {total:.0f}s")
    if run.findings:
        print("== findings ==")
        for f in run.findings:
            print(
                f"  - {f['screen']} ({f['seconds']}s): {f['shown']}\n    cause: {f['cause']}"
            )
    if run.console:
        print("== browser console errors ==")
        for line in run.console[:20]:
            print("  ", line)
    if args.calls and Path(args.calls).exists():
        print("== calls to the stub platform ==")
        for line in Path(args.calls).read_text().splitlines():
            call = json.loads(line)
            if call["path"] != "/api/v1/apps/catalog":
                body = json.dumps(call["body"])[:160] if call["body"] else ""
                print(f"  {call['method']} {call['path']} {body}")
    (Path(args.shots) / "report.json").write_text(
        json.dumps(
            {
                "results": run.results,
                "findings": run.findings,
                "total": total,
                "console": run.console,
                "screens": state.get("screens"),
            },
            indent=2,
        )
    )
    sys.exit(0 if all(r[0] for r in run.results) and len(run.results) == 8 else 1)


if __name__ == "__main__":
    main()
