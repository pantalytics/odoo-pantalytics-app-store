#!/usr/bin/env python3
"""The release gate's trial run: the old database, the new code (README, Release gate).

    python3 release_run.py --old DIR --new DIR [--path DIR ...] [--modules a,b]

release_gate.py reads the source; this runs it. It installs the modules from
--old, then plays what a host such as CloudPepper does:

1. the new code starts on the old database. The host does this before every
   upgrade, and stays there when the upgrade fails. Signing in and reading
   contacts must work, or the host may never run the upgrade at all;
2. `-u` runs while something else writes contacts and the modules' own crons
   are busy. It must finish, and everything must work afterwards.

Needs Odoo (--odoo, default `odoo`) and PostgreSQL through the PG* variables,
and Playwright for the steps in a browser.
"""

import argparse
import ast
import filecmp
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from http.cookiejar import CookieJar
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

PORTS = [int(os.environ.get("RELEASE_RUN_PORT", "8169")) + extra for extra in (0, 5)]
ACTIONS = os.environ.get("GITHUB_ACTIONS")
NOTE, ERROR = ("::warning::", "::error::") if ACTIONS else ("note: ", "")
DB = os.environ.get("RELEASE_RUN_DB", "release_run")
# Contacts as an integration writes them. Not the cards of the users: Odoo itself
# recomputes those whenever a module brings groups, which no release can avoid.
WRITER = """
UPDATE res_partner SET comment = 'tick ' || clock_timestamp()
 WHERE id IN (SELECT id FROM res_partner p WHERE NOT EXISTS
              (SELECT FROM res_users u WHERE u.partner_id = p.id) ORDER BY id LIMIT 20);
"""


def psql(query, db=DB, check=True):
    done = subprocess.run(
        ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", db, "-c", query],
        capture_output=True,
        text=True,
    )
    if check and done.returncode:
        raise RuntimeError(done.stderr.strip())
    return done.stdout.strip()


def manifests(folder):
    return {
        path.parent.name: ast.literal_eval(path.read_text())
        for path in Path(folder).glob("*/__manifest__.py")
    }


def same(one, two):
    compared = filecmp.dircmp(one, two, ignore=["__pycache__"])

    def equal(pair):
        if pair.left_only or pair.right_only or pair.funny_files:
            return False
        _match, differ, errors = filecmp.cmpfiles(
            pair.left, pair.right, pair.common_files, shallow=False
        )
        return not differ and not errors and all(map(equal, pair.subdirs.values()))

    return equal(compared)


class Odoo:
    def __init__(self, command, data, paths):
        self.command, self.data, self.paths = command.split(), data, paths

    def args(self, code, db, *extra):
        paths = ",".join([str(code), *self.paths])
        return [
            *self.command,
            f"--addons-path={paths}",
            f"--data-dir={self.data}",
            "-d",
            db,
            f"--db-filter=^{db}$",
            "--log-level=warn",
            *extra,
        ]

    def knows(self, option):
        command = [*self.command, "server", "--help"]
        done = subprocess.run(command, capture_output=True, text=True, timeout=120)
        return option in done.stdout

    def run(self, code, db, *extra, timeout=1500):
        done = subprocess.run(
            self.args(code, db, "--stop-after-init", "--no-http", *extra),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        return done.returncode, done.stdout

    def serve(self, code, db, log, port):
        process = subprocess.Popen(
            self.args(
                code,
                db,
                f"--http-port={port}",
                f"--gevent-port={port + 1}",
                "--max-cron-threads=0",
                "--workers=0",
            ),
            stdout=log,
            stderr=log,
        )
        for _ in range(120):
            time.sleep(1)
            if process.poll() is not None:
                break
            try:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/web/health", timeout=10
                )
                break
            except OSError:
                pass
        return process


class Visitor:
    """An administrator who signs in and does the first things of the day."""

    def __init__(self, db, port):
        self.db, self.url = db, f"http://127.0.0.1:{port}"
        self.web = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar())
        )

    def get(self, path):
        with self.web.open(f"{self.url}{path}", timeout=180) as answer:
            return answer.read().decode(errors="replace")

    def rpc(self, path, **params):
        request = urllib.request.Request(
            f"{self.url}{path}",
            json.dumps({"jsonrpc": "2.0", "params": params}).encode(),
            {"Content-Type": "application/json"},
        )
        with self.web.open(request, timeout=180) as answer:
            data = json.load(answer)
        if "AccessError" in data.get("error", {}).get("data", {}).get("name", ""):
            raise PermissionError(data["error"]["data"]["message"])
        if "error" in data:
            raise RuntimeError(
                data["error"].get("data", {}).get("message") or data["error"]["message"]
            )
        return data["result"]

    def call(self, model, method, *args, **kwargs):
        return self.rpc(
            "/web/dataset/call_kw",
            model=model,
            method=method,
            args=list(args),
            kwargs=kwargs,
        )

    def sign_in(self):
        user = self.rpc(
            "/web/session/authenticate", db=self.db, login="admin", password="admin"
        )
        if not user.get("uid"):
            raise RuntimeError("no user")

    def assets(self):
        for path in re.findall(
            r'(?:src|href)="(/web/assets/[^"]+)"', self.get("/odoo")
        ):
            text = self.get(path)
            if ".css" in path and "A css error occured" in text:
                raise RuntimeError(f"style error in {path}")

    def contact(self):
        ids = self.call("res.partner", "create", {"name": "Release run"})
        self.call("res.partner", "write", ids, {"phone": "1"})
        self.call("res.partner", "unlink", ids)

    def form(self):
        """The browser refuses a form with a field the server does not know."""
        views = self.call(
            "res.partner",
            "get_views",
            [[False, "form"], [False, "list"], [False, "search"]],
        )
        known = views["models"]["res.partner"]["fields"]

        def walk(node):
            for child in node:
                if child.tag != "field":
                    walk(child)
                elif child.get("name") not in known:
                    raise RuntimeError(f"unknown field {child.get('name')}")

        walk(ElementTree.fromstring(views["views"]["form"]["arch"]))

    def own_models(self, modules):
        models = psql(
            "SELECT DISTINCT m.model FROM ir_model m JOIN ir_model_data d "
            "ON d.model = 'ir.model' AND d.res_id = m.id "
            f"WHERE d.module IN ({modules}) AND NOT m.transient "
            # Odoo 18 does not store which models are abstract: those have no table.
            "AND NOT COALESCE((to_jsonb(m)->>'abstract')::boolean, "
            "to_regclass(replace(m.model, '.', '_')) IS NULL)",
            self.db,
        ).splitlines()
        for model in models:
            try:
                self.read_all(model)
            except PermissionError:
                pass  # closed to an administrator on purpose

    def read_all(self, model):
        fields = [
            name
            for name, field in self.call(
                model, "fields_get", attributes=["store", "type"]
            ).items()
            if field.get("store") and field["type"] != "binary"
        ]
        self.call(model, "search_read", [], fields, limit=5)

    def visit(self, modules):
        """[(step, always needed, error or None)]. "Always needed" holds on a
        database that has not been upgraded yet too."""
        steps = [
            ("login page", True, lambda: self.get("/web/login")),
            ("sign in", True, self.sign_in),
            ("web client", True, lambda: self.get("/odoo")),
            ("styles and scripts", True, self.assets),
            (
                "contacts",
                True,
                lambda: self.call(
                    "res.partner",
                    "web_search_read",
                    [],
                    {"display_name": {}, "email": {}},
                    limit=80,
                ),
            ),
            (
                "contact form",
                False,
                self.form,
            ),
            (
                "users",
                True,
                lambda: self.call("res.users", "web_search_read", [], {"login": {}}),
            ),
            (
                "apps",
                True,
                lambda: self.call(
                    "ir.module.module", "web_search_read", [], {"name": {}}, limit=80
                ),
            ),
            ("create and edit a contact", False, self.contact),
            (
                "settings",
                False,
                lambda: self.call("res.config.settings", "create", [{}]),
            ),
            ("the modules' own records", False, lambda: self.own_models(modules)),
        ]
        with Screen(self.url) if sync_playwright else nullcontext() as screen:
            if screen:
                steps += [
                    ("signing in with a browser", True, screen.sign_in),
                    ("contacts in the browser", False, screen.contacts),
                    ("a new contact in the browser", False, screen.new_contact),
                ]
            yield from self.walk(steps)

    def walk(self, steps):
        for name, needed, step in steps:
            error = None
            try:
                step()
            except Exception as failure:  # any failure is the finding
                error = (
                    f"{type(failure).__name__}: {str(failure).splitlines()[0][:300]}"
                )
            yield name, needed, error


class Screen:
    """The same administrator in a real browser. A script or template that
    breaks leaves a white screen while the server answers everything."""

    def __init__(self, url):
        self.url, self.errors = url, []

    def __enter__(self):
        self.driver = sync_playwright().start()
        self.browser = self.driver.chromium.launch(args=["--no-sandbox"])
        self.page = self.browser.new_page()
        self.page.set_default_timeout(45000)
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        return self

    def __exit__(self, *_error):
        self.browser.close()
        self.driver.stop()

    def expect(self, selector):
        """The element shows, and no error dialog opens on top of it."""
        try:
            self.page.locator(f"{selector}, .o_error_dialog").first.wait_for()
            self.page.wait_for_timeout(1500)
            dialog = self.page.locator(".o_error_dialog")
            if dialog.count():
                raise RuntimeError(f"error dialog: {dialog.first.inner_text()}")
        except Exception as error:
            raise RuntimeError(" ".join([*self.errors, str(error)])) from None
        finally:
            self.errors.clear()

    def sign_in(self):
        self.page.goto(f"{self.url}/web/login")
        self.page.fill("input[name=login]", "admin")
        self.page.fill("input[name=password]", "admin")
        self.page.click("button[type=submit]")
        self.expect(".o_main_navbar")

    def contacts(self):
        self.page.goto(f"{self.url}/odoo/contacts")
        self.expect(".o_main_navbar")
        if "/action-" in self.page.url or not self.page.url.endswith("/contacts"):
            self.page.goto(f"{self.url}/odoo/action-base.action_partner_form")
        self.expect(".o_kanban_view, .o_list_view")

    def new_contact(self):
        self.page.goto(f"{self.url}/odoo/action-base.action_partner_form/new")
        self.expect(".o_form_view")


class Traffic:
    """What goes on in the database while the host upgrades it: contacts are
    written, and the modules' crons are running (Odoo holds their row)."""

    def __init__(self, db, modules):
        self.db, self.busy = db, threading.Event()
        self.lock = subprocess.Popen(
            ["psql", "-Xq", db],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            text=True,
        )
        self.lock.stdin.write(
            "BEGIN; SELECT c.id FROM ir_cron c JOIN ir_model_data d ON d.model = 'ir.cron' "
            f"AND d.res_id = c.id WHERE d.module IN ({modules}) FOR UPDATE OF c;\n"
        )
        self.lock.stdin.flush()
        self.thread = threading.Thread(target=self.write)
        self.thread.start()

    def write(self):
        while not self.busy.wait(0.2):
            psql(WRITER, self.db, check=False)

    def stop(self):
        self.busy.set()
        self.thread.join()
        self.lock.stdin.close()
        self.lock.wait()


def last_error(log):
    lines = [
        line
        for line in log.splitlines()
        if re.search(r"(Error|ERROR|CRITICAL)\b", line)
    ]
    return "\n".join(f"    {line[:300]}" for line in lines[-4:])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--old", required=True, help="the code the database runs on")
    parser.add_argument("--new", required=True, help="the code of the release")
    parser.add_argument("--path", action="append", default=[], help="more addons")
    parser.add_argument("--modules", help="default: every module in both folders")
    parser.add_argument("--odoo", default="odoo")
    options = parser.parse_args()
    old, new = manifests(options.old), manifests(options.new)
    known = {**new}
    for folder in options.path:
        known.update(manifests(folder))

    def missing(name, seen):
        """Dependencies that are neither here nor in this Odoo."""
        if name in seen:
            return set()
        seen.add(name)
        if name not in known:
            return {name} - {"base"}
        return set().union(
            *(missing(d, seen) for d in known[name].get("depends", ["base"]))
        )

    names = []
    for name in options.modules.split(",") if options.modules else sorted(old):
        if name not in new or not old[name].get("installable", True):
            continue
        if not options.modules and same(
            Path(options.old, name), Path(options.new, name)
        ):
            continue
        if lacking := missing(name, set()):
            print(f"{NOTE}{name} is not tried: it needs {', '.join(sorted(lacking))}.")
        else:
            names.append(name)
    if not names:
        print("release run: no changed module to try.")
        return
    quoted = ",".join(f"'{name}'" for name in names)
    trial = f"{DB}_trial"
    drop = [f"DROP DATABASE IF EXISTS {db} WITH (FORCE)" for db in (DB, trial)]

    def visit(stage, db, port, strict):
        failures = []
        with tempfile.TemporaryFile("w+") as log:
            process = odoo.serve(options.new, db, log, port)
            try:
                for name, needed, error in Visitor(db, port).visit(quoted):
                    if error and (needed or strict):
                        failures.append(f"{stage}: {name} fails. {error}")
                    elif error:
                        print(f"{NOTE}{name}: fails until the upgrade has run. {error}")
            finally:
                process.terminate()
                try:
                    process.wait(20)
                except subprocess.TimeoutExpired:
                    process.kill()
            log.seek(0)
            if failures:
                print(last_error(log.read()))
        return failures

    def upgrade():
        traffic = Traffic(DB, quoted)
        try:
            code, log = odoo.run(options.new, DB, "-u", ",".join(names))
        finally:
            traffic.stop()
        if code:
            return [f"The upgrade fails (exit {code}).\n{last_error(log)}"]
        failures = []
        for name in names:
            want = new[name]["version"]
            state = psql(
                "SELECT latest_version || ' ' || state FROM ir_module_module "
                f"WHERE name = '{name}'"
            )
            if not re.fullmatch(rf"(.*\.)?{re.escape(want)} installed", state):
                failures.append(
                    f"{name} is at '{state}' after the upgrade, not {want}."
                )
        return failures or visit("After the upgrade", DB, PORTS[1], strict=True)

    with tempfile.TemporaryDirectory() as data:
        odoo = Odoo(options.odoo, data, options.path)
        for query in drop:
            psql(query, "postgres")
        print(f"Installing {', '.join(names)} as they were", flush=True)
        # Odoo 18 loads demo data by itself and does not know the option.
        demo = ["--with-demo"] if odoo.knows("--with-demo") else []
        code, log = odoo.run(options.old, DB, "-i", ",".join(names), *demo)
        if code:
            sys.exit(f"The old version does not install, so no trial.\n{log[-3000:]}")
        psql(f"CREATE DATABASE {trial} TEMPLATE {DB}", "postgres")
        store = Path(data, "filestore")
        if (store / DB).exists():
            shutil.copytree(store / DB, store / trial)
        with ThreadPoolExecutor() as pool:
            behind = pool.submit(
                visit, "New code, old database", trial, PORTS[0], strict=False
            )
            failures = upgrade() + behind.result()
        for query in drop:
            psql(query, "postgres")
    for failure in failures:
        print(ERROR + (failure.replace("\n", "%0A") if ERROR else failure))
    if failures:
        sys.exit(1)
    print("release run: ok" + ("" if sync_playwright else ", without a browser"))


if __name__ == "__main__":
    main()
