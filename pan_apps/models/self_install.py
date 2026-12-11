# SPDX-License-Identifier: AGPL-3.0-or-later
"""Putting an app's code on this Odoo ourselves, for an Odoo no provider of
ours can reach (self-hosted). Pure: no model, no environment of Odoo's; the
paths come in as arguments, so the tests run it on a folder of their own.

**Where the code comes from.** The archive of exactly the commit the catalog
names, from `codeload.github.com`. GitHub puts everything in that archive
under one folder, `<repo>-<commit>`; an archive with anything else in it is
not that commit and is refused. Unpacking takes plain files only: no
absolute path, no `..`, no link.

**What is taken.** The app's module plus every module in its `depends`
closure that Odoo does not know yet, from the app's archive and the
archives of the repositories it requires. Nothing else.

**Where it goes.** `<addons_data_dir>/<module>`, one folder per module, the
commit in `<module>/.pan_commit`. Each folder is swapped in whole: the new
code is written to `<module>.pan_new`, the folder there now moved to
`<module>.pan_old`, the new one renamed in. Both sit in a staging folder
next to the addons folder (same disk, so the renames are atomic), not in
it: Odoo reads every folder of its addons folder as a module and stops at a
name that is not one. `Swap.rollback` puts the old folders back,
`Swap.finish` removes them once the install went through.

**Python packages.** Pinned (`name==version`), installed by pip into a
folder of our own (`<data_dir>/pan_apps_python/<series>`) that goes to the
front of `sys.path`. The platform's pins are tested against Odoo's image and
win over a package Odoo already has (AI Pro pins a newer `cryptography` and
`pyOpenSSL` next to `pydantic-ai-slim`): Debian's older copies would
otherwise shadow what the app needs. A package this process imported
before pip ran stays the old one until Odoo restarts; that is logged.
"""

import ast
import importlib
import importlib.util
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

import requests

_logger = logging.getLogger(__name__)

CODELOAD = "https://codeload.github.com/{owner}/{repo}/zip/{commit}"
MAX_DOWNLOAD = 200 * 1024 * 1024
MAX_UNPACKED = 1024 * 1024 * 1024
DOWNLOAD_TIMEOUT = (10, 120)
PIP_TIMEOUT = 900
COMMIT_FILE = ".pan_commit"
NEW_SUFFIX = ".pan_new"
OLD_SUFFIX = ".pan_old"

REPO_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$"
)
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
MODULE_RE = re.compile(r"^\w{1,256}$")
PIN_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[A-Za-z0-9._,-]+\])?==([A-Za-z0-9][A-Za-z0-9._+!-]*)$"
)


class SelfInstallError(Exception):
    """Something the person can read on the app's card."""


# ---- where things go ---------------------------------------------------


def staging_dir(data_dir, series):
    return os.path.join(data_dir, "pan_apps_staging", series)


def python_dir(data_dir, series):
    return os.path.join(data_dir, "pan_apps_python", series)


def put_first_on_path(path):
    """`path` at the front of sys.path, once: the pinned packages in it win
    over older copies Odoo's environment has."""
    if sys.path[:1] != [path]:
        while path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)
    return path


def add_python_path(data_dir, series):
    """Our packages folder at the front of sys.path."""
    return put_first_on_path(python_dir(data_dir, series))


def installed_commit(addons_dir, module):
    """The commit this module's folder was installed from, or None when we
    did not put it there."""
    try:
        with open(os.path.join(addons_dir, module, COMMIT_FILE)) as handle:
            value = handle.read().strip()
    except OSError:
        return None
    return value if COMMIT_RE.match(value) else None


def ensure_writable(path):
    """Odoo creates its addons folder read-only for its own user ("will need
    manual +w to activate it"); its owner may open it."""
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    if not os.access(path, os.W_OK):
        try:
            os.chmod(path, os.stat(path).st_mode | stat.S_IWUSR | stat.S_IXUSR)
        except OSError:
            pass
    if not os.access(path, os.W_OK):
        raise SelfInstallError(
            f"Odoo cannot write its addons folder {path}. Give the user Odoo runs as write access to it."
        )


# ---- the catalog's source ---------------------------------------------


def parse_repo(url):
    """(owner, repo) of a GitHub repository URL; anything else is refused."""
    match = REPO_RE.match(url or "") if isinstance(url, str) else None
    if not match:
        raise SelfInstallError(f"{url!r} is not a GitHub repository.")
    return match.group(1), match.group(2)


def commit_for(entry, series):
    commits = entry.get("commits") if isinstance(entry, dict) else None
    commit = commits.get(series) if isinstance(commits, dict) else None
    if not isinstance(commit, str) or not COMMIT_RE.match(commit):
        return None
    return commit


def archives(source, series):
    """[(owner, repo, commit)] to download for this series: the app's
    repository first, then the ones it requires."""
    if not isinstance(source, dict):
        raise SelfInstallError(
            "Pantalytics did not say where this app's code is. Refresh Apps and try again."
        )
    commit = commit_for(source, series)
    if not commit:
        raise SelfInstallError(f"This app is not available for Odoo {series}.")
    result = [(*parse_repo(source.get("repo")), commit)]
    for entry in source.get("requires") or []:
        if not isinstance(entry, dict):
            continue
        required = commit_for(entry, series)
        if not required:
            raise SelfInstallError(
                f"{entry.get('repo')} has no version for Odoo {series}."
            )
        result.append((*parse_repo(entry.get("repo")), required))
    return result


def parse_pins(pins):
    """[(name, version, requirement)] of `name==version` pins; anything
    else (an option, a URL, a range) is refused."""
    result = []
    for pin in pins or []:
        match = PIN_RE.match(pin.strip()) if isinstance(pin, str) else None
        if not match:
            raise SelfInstallError(
                f"{pin!r} is not a pinned Python package (name==version)."
            )
        result.append((match.group(1), match.group(3), pin.strip()))
    return result


# ---- download and unpack ----------------------------------------------


def download(owner, repo, commit, target, session=None):
    """The archive of exactly this commit, into the file `target`."""
    url = CODELOAD.format(owner=owner, repo=repo, commit=commit)
    session = session or requests
    try:
        response = session.get(
            url, stream=True, timeout=DOWNLOAD_TIMEOUT, allow_redirects=False
        )
    except requests.RequestException as error:
        raise SelfInstallError(f"GitHub did not answer for {repo}: {error}") from error
    with response:
        if response.status_code != 200:
            raise SelfInstallError(
                f"GitHub has no archive of {owner}/{repo} at {commit[:12]} (HTTP {response.status_code})."
            )
        size = int(response.headers.get("Content-Length") or 0)
        if size > MAX_DOWNLOAD:
            raise SelfInstallError(f"The archive of {repo} is too large.")
        total = 0
        with open(target, "wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD:
                    raise SelfInstallError(f"The archive of {repo} is too large.")
                handle.write(chunk)
    return target


def _is_link(info):
    return stat.S_ISLNK(info.external_attr >> 16)


def safe_extract(archive, target, repo, commit):
    """Unpack the archive into `target` and return the folder of the
    commit. Refused: an archive whose top folder is not `<repo>-<commit>`,
    an absolute path, a `..`, a link, or more than MAX_UNPACKED bytes."""
    top = f"{repo}-{commit}"
    try:
        zipped = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as error:
        raise SelfInstallError(f"The download of {repo} is not an archive.") from error
    with zipped:
        # GitHub writes the commit as the archive's comment.
        comment = zipped.comment.decode("ascii", "replace").strip()
        if comment and comment != commit:
            raise SelfInstallError(
                f"The archive of {repo} is not commit {commit[:12]}: it says {comment[:12]}."
            )
        infos = zipped.infolist()
        total = 0
        for info in infos:
            name = info.filename
            parts = name.replace("\\", "/").split("/")
            if (
                name.startswith(("/", "\\"))
                or re.match(r"^[A-Za-z]:", name)
                or ".." in parts
                or "\\" in name
            ):
                raise SelfInstallError(
                    f"The archive of {repo} holds an unsafe path: {name}"
                )
            if parts[0] != top:
                raise SelfInstallError(
                    f"The archive of {repo} is not commit {commit[:12]}: it holds {parts[0]}."
                )
            if _is_link(info):
                raise SelfInstallError(f"The archive of {repo} holds a link: {name}")
            total += info.file_size
            if total > MAX_UNPACKED:
                raise SelfInstallError(f"The archive of {repo} unpacks too large.")
        if not infos:
            raise SelfInstallError(f"The archive of {repo} is empty.")
        root = os.path.realpath(target)
        for info in infos:
            path = os.path.realpath(os.path.join(root, info.filename))
            if not path.startswith(root + os.sep):
                raise SelfInstallError(
                    f"The archive of {repo} holds an unsafe path: {info.filename}"
                )
            if info.is_dir():
                os.makedirs(path, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with zipped.open(info) as source, open(path, "wb") as handle:
                shutil.copyfileobj(source, handle)
    return os.path.join(target, top)


def read_manifest(path):
    try:
        with open(os.path.join(path, "__manifest__.py")) as handle:
            manifest = ast.literal_eval(handle.read())
    except (OSError, ValueError, SyntaxError):
        return None
    return manifest if isinstance(manifest, dict) else None


def find_modules(root):
    """{name: (path, manifest)} of every module folder under `root`. The
    first one found keeps the name."""
    found = {}
    for current, dirs, files in os.walk(root):
        dirs.sort()
        if "__manifest__.py" not in files:
            continue
        dirs[:] = []  # a module's own folders hold no modules
        name = os.path.basename(current)
        manifest = read_manifest(current)
        if manifest is None or not MODULE_RE.match(name) or name in found:
            continue
        found[name] = (current, manifest)
    return found


def closure(app, found, known):
    """The modules to place, app first: `app` and every module in its
    `depends` closure that `known` (a name -> bool) says Odoo does not have.
    A dependency neither known nor in `found` is refused."""
    if app not in found:
        raise SelfInstallError(f"The module {app} is not in the app's repository.")
    order, todo = [], [app]
    while todo:
        name = todo.pop(0)
        if name in order:
            continue
        order.append(name)
        for dep in found[name][1].get("depends") or []:
            if dep in order or dep in todo:
                continue
            if dep in found and not known(dep):
                todo.append(dep)
            elif not known(dep):
                raise SelfInstallError(
                    f"{name} needs the module {dep}, which is in none of its repositories."
                )
    return order


def fetch(source, series, app, workdir, known, session=None):
    """Download, check and unpack the app's archives into `workdir`.
    Returns {module: (path, manifest, commit)} of the modules to place."""
    found = {}
    for index, (owner, repo, commit) in enumerate(archives(source, series)):
        archive = os.path.join(workdir, f"{index}.zip")
        download(owner, repo, commit, archive, session=session)
        unpacked = os.path.join(workdir, str(index))
        os.makedirs(unpacked)
        root = safe_extract(archive, unpacked, repo, commit)
        os.remove(archive)
        for name, (path, manifest) in find_modules(root).items():
            found.setdefault(name, (path, manifest, commit))
    plain = {name: (path, manifest) for name, (path, manifest, _c) in found.items()}
    return {name: found[name] for name in closure(app, plain, known)}


# ---- the swap ----------------------------------------------------------


class Swap:
    """Module folders swapped into the addons folder, undoable until
    `finish`."""

    def __init__(self, addons_dir, staging):
        self.addons_dir = addons_dir
        self.staging = staging
        self.placed = []  # (module, had an old folder)

    def place(self, modules):
        """modules: {name: (path, manifest, commit)}."""
        ensure_writable(self.addons_dir)
        os.makedirs(self.staging, exist_ok=True)
        for name, (path, _manifest, commit) in modules.items():
            new = os.path.join(self.staging, name + NEW_SUFFIX)
            old = os.path.join(self.staging, name + OLD_SUFFIX)
            target = os.path.join(self.addons_dir, name)
            for leftover in (new, old):
                shutil.rmtree(leftover, ignore_errors=True)
            shutil.copytree(path, new, symlinks=False)
            with open(os.path.join(new, COMMIT_FILE), "w") as handle:
                handle.write(commit + "\n")
            had_old = os.path.isdir(target)
            if had_old:
                os.replace(target, old)
            self.placed.append((name, had_old))
            os.replace(new, target)
        return [name for name, _had in self.placed]

    def rollback(self, keep=()):
        """Put the old folders back, except for `keep`: modules Odoo
        already finished with the new code (it commits module by module),
        which must keep it."""
        for name, had_old in reversed(self.placed):
            target = os.path.join(self.addons_dir, name)
            old = os.path.join(self.staging, name + OLD_SUFFIX)
            if name in keep:
                shutil.rmtree(old, ignore_errors=True)
                continue
            shutil.rmtree(target, ignore_errors=True)
            if had_old and os.path.isdir(old):
                os.replace(old, target)
        self.placed = []

    def finish(self):
        for name, _had in self.placed:
            shutil.rmtree(
                os.path.join(self.staging, name + OLD_SUFFIX), ignore_errors=True
            )
        self.placed = []


def workdir(staging):
    os.makedirs(staging, exist_ok=True)
    return tempfile.mkdtemp(prefix="download-", dir=staging)


# ---- Python packages ---------------------------------------------------


def stale_imports(target):
    """Top-level packages now in `target` that this process already imported
    from elsewhere: they stay the old version until Odoo restarts."""
    try:
        entries = os.listdir(target)
    except OSError:
        return []
    own = os.path.realpath(target) + os.sep
    stale = []
    for entry in sorted(entries):
        name = entry[:-3] if entry.endswith(".py") else entry
        if not name.isidentifier() or name == "__pycache__":
            continue
        module = sys.modules.get(name)
        where = getattr(module, "__file__", None) if module else None
        if where and not os.path.realpath(where).startswith(own):
            stale.append(name)
    return stale


def pip_available():
    return importlib.util.find_spec("pip") is not None


def install_python(pins, target, run=None):
    """pip install the pinned packages, as given, into `target` and put it
    first on sys.path. A pin may override a package Odoo already has: the
    platform tests its pins. Says so plainly when pip is missing or fails."""
    parsed = parse_pins(pins)
    if not parsed:
        return []
    if not pip_available():
        raise SelfInstallError(
            f"This app needs Python packages ({', '.join(r for _n, _v, r in parsed)}) and pip is not installed for the Python Odoo runs on ({sys.executable}). Install pip and try again."
        )
    os.makedirs(target, exist_ok=True)
    run = run or subprocess.run
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--upgrade",
        "--target",
        target,
        "--upgrade-strategy",
        "only-if-needed",
        *[req for _n, _v, req in parsed],
    ]
    try:
        result = run(command, capture_output=True, text=True, timeout=PIP_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        raise SelfInstallError(f"pip did not run: {error}") from error
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-3:]
        raise SelfInstallError(
            "pip could not install the app's Python packages: " + " ".join(tail)[:300]
        )
    put_first_on_path(target)
    importlib.invalidate_caches()
    stale = stale_imports(target)
    if stale:
        _logger.warning(
            "[Apps] Python packages %s were upgraded; restart Odoo to load the new versions.",
            ", ".join(stale),
        )
    return [req for _n, _v, req in parsed]
