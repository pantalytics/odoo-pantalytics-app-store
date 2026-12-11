# SPDX-License-Identifier: AGPL-3.0-or-later
"""Putting an app's code on this Odoo ourselves, for an Odoo no provider of
ours can reach (self-hosted). Pure: no model, no environment of Odoo's; the
paths come in as arguments, so the tests run it on a folder of their own.

**Where the code comes from.** The archive of exactly the commit the catalog
names, from `codeload.github.com`, and only of a repository of ours or of
the OCA (`ALLOWED_OWNERS`). GitHub puts everything in that archive
under one folder, `<repo>-<commit>`; an archive with anything else in it is
not that commit and is refused. Unpacking takes plain files only: no
absolute path, no `..`, no link.

**What is taken.** The app's module plus every module in its `depends`
closure that Odoo does not know yet, from the app's archive and the
archives of the repositories it requires. Nothing else.

**Where it goes.** `<addons_data_dir>/<module>`, one folder per module, the
commit in `<module>/.pan_commit`, and where it came from (repository,
series, the app that placed it) in `<module>/.pan_source`. A module another
app placed is not replaced (`to_place`): only the app that placed it moves
it to another commit of the same repository. Each folder is swapped in whole: the new
code is written to `<module>.pan_new`, the folder there now moved to
`<module>.pan_old`, the new one renamed in. Both sit in a staging folder
next to the addons folder (same disk, so the renames are atomic), not in
it: Odoo reads every folder of its addons folder as a module and stops at a
name that is not one. `Swap.rollback` puts the old folders back,
`Swap.finish` removes them once the install went through. A process killed
in the middle leaves a `.pan_old`: `recover` puts it back when the folder
it came from is gone or broken, before any swap and when `pan_apps` loads.

**One at a time.** Every database of this server shares the addons folder:
`locked` takes a lock file in the staging folder (`fcntl.flock`, not
waiting). Whoever does not get it leaves the work for the next cron run.

**Python packages.** Pinned (`name==version`), installed by pip into a
folder of our own (`<data_dir>/pan_apps_python/<series>`) that goes to the
front of `sys.path`. The platform's pins are tested against Odoo's image and
win over a package Odoo already has (AI Pro pins a newer `cryptography` and
`pyOpenSSL` next to `pydantic-ai-slim`): Debian's older copies would
otherwise shadow what the app needs. Wheels only (`--only-binary=:all:`):
no source package runs a setup.py here. When the catalog says the list is
a full lock with hashes (`python_lock`), pip installs exactly it
(`--no-deps --require-hashes`). Odoo
imports some of these (Debian's `typing_extensions`, `cryptography`...)
before any addon loads, so right after pip and whenever `pan_apps` loads,
every module the folder provides that was imported from elsewhere is
forgotten (`use_our_packages`): the next import takes ours.
"""

import ast
import contextlib
import fcntl
import importlib
import importlib.util
import json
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
SOURCE_FILE = ".pan_source"
LOCK_FILE = ".lock"
# The GitHub owners whose repositories this Odoo takes code from.
ALLOWED_OWNERS = ("pantalytics", "OCA")
NEW_SUFFIX = ".pan_new"
OLD_SUFFIX = ".pan_old"

REPO_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$"
)
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
MODULE_RE = re.compile(r"^\w{1,256}$")
LOCK_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[A-Za-z0-9._,-]+\])?==([A-Za-z0-9][A-Za-z0-9._+!-]*)"
    r"(?: --hash=sha256:[0-9a-f]{64})+$"
)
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
    """Our packages folder at the front of sys.path, and the packages in it
    that Odoo already imported from elsewhere forgotten, so the next import
    takes ours (see `use_our_packages`)."""
    path = put_first_on_path(python_dir(data_dir, series))
    use_our_packages(path)
    return path


def installed_commit(addons_dir, module):
    """The commit this module's folder was installed from, or None when we
    did not put it there."""
    try:
        with open(os.path.join(addons_dir, module, COMMIT_FILE)) as handle:
            value = handle.read().strip()
    except OSError:
        return None
    return value if COMMIT_RE.match(value) else None


def placed_commits(addons_dir):
    """{module: commit} of every folder we placed in the addons folder."""
    try:
        names = os.listdir(addons_dir)
    except OSError:
        return {}
    result = {}
    for name in names:
        if MODULE_RE.match(name):
            commit = installed_commit(addons_dir, name)
            if commit:
                result[name] = commit
    return result


def placement(addons_dir, module):
    """Where a folder we placed came from: {repo, series, app, commit}, or
    None (not ours, or placed before this was written down)."""
    try:
        with open(os.path.join(addons_dir, module, SOURCE_FILE)) as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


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
    owner = match.group(1)
    if owner.lower() not in {allowed.lower() for allowed in ALLOWED_OWNERS}:
        raise SelfInstallError(
            f"{url} is not a repository of Pantalytics or the OCA; this Odoo takes no code from it."
        )
    return owner, match.group(2)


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


def parse_lock(lines):
    """[(name, version, line)] of a full lock: every line `name==version`
    followed by one or more `--hash=sha256:<64 hex>`; anything else is
    refused."""
    result = []
    for line in lines or []:
        line = " ".join(line.split()) if isinstance(line, str) else None
        match = LOCK_RE.match(line) if line else None
        if not match:
            raise SelfInstallError(
                f"{line!r} is not a locked Python package (name==version --hash=sha256:...)."
            )
        result.append((match.group(1), match.group(3), line))
    return result


def python_for(source, series):
    """(lines, lock) of the Python packages the app needs on this series:
    `python` is {series: [lines]} (a series not in it needs nothing), or an
    older flat list of pins; `python_lock` says the lines are a full,
    hashed lock."""
    if not isinstance(source, dict):
        return [], False
    python = source.get("python")
    if isinstance(python, dict):
        python = python.get(series)
    if not isinstance(python, list):
        return [], False
    return python, source.get("python_lock") is True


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
    Returns {module: (path, manifest, commit, "owner/repo")} of the modules
    to place."""
    found = {}
    for index, (owner, repo, commit) in enumerate(archives(source, series)):
        archive = os.path.join(workdir, f"{index}.zip")
        download(owner, repo, commit, archive, session=session)
        unpacked = os.path.join(workdir, str(index))
        os.makedirs(unpacked)
        root = safe_extract(archive, unpacked, repo, commit)
        os.remove(archive)
        for name, (path, manifest) in find_modules(root).items():
            found.setdefault(name, (path, manifest, commit, f"{owner}/{repo}"))
    plain = {name: (entry[0], entry[1]) for name, entry in found.items()}
    return {name: found[name] for name in closure(app, plain, known)}


def to_place(modules, addons_dir, app):
    """Split the fetched modules into (to place, kept). The app's own module
    is placed unless it is already at that commit. A dependency already in
    the addons folder is replaced only when the app asking for it placed it
    from the same repository and the commit differs; one another app placed
    (or anybody else) stays, and is logged."""
    place, kept = {}, []
    for name, entry in modules.items():
        commit, repo = entry[2], entry[3]
        here = installed_commit(addons_dir, name)
        if here == commit:
            continue  # already there
        if name == app or not os.path.isdir(os.path.join(addons_dir, name)):
            place[name] = entry
            continue
        info = placement(addons_dir, name) or {}
        if here and info.get("app") == app and info.get("repo") == repo:
            place[name] = entry
            continue
        kept.append(name)
        _logger.info(
            "[Apps] %s keeps the module %s as it is (placed by %s from %s at %s), not %s at %s.",
            app,
            name,
            info.get("app") or "someone else",
            info.get("repo") or "elsewhere",
            (here or "?")[:12],
            repo,
            commit[:12],
        )
    return place, kept


# ---- the swap ----------------------------------------------------------


def recover(addons_dir, staging, downloads=True):
    """Clean up after a swap a killed process left half done. A `.pan_old`
    whose module folder is gone or has no manifest goes back; any other
    leftover is removed, downloads too unless `downloads` is false (the
    swap's own download is in there). Call with the lock held."""
    try:
        entries = os.listdir(staging)
    except OSError:
        return []
    restored = []
    for entry in sorted(entries):
        path = os.path.join(staging, entry)
        if entry.endswith(OLD_SUFFIX):
            name = entry[: -len(OLD_SUFFIX)]
            target = os.path.join(addons_dir, name)
            if MODULE_RE.match(name) and not os.path.isfile(
                os.path.join(target, "__manifest__.py")
            ):
                shutil.rmtree(target, ignore_errors=True)
                try:
                    os.replace(path, target)
                    restored.append(name)
                    _logger.warning(
                        "[Apps] put the code of %s back from an interrupted swap.", name
                    )
                except OSError as error:
                    _logger.warning("[Apps] could not put %s back: %s", name, error)
                continue
            shutil.rmtree(path, ignore_errors=True)
        elif entry.endswith(NEW_SUFFIX) or (
            downloads and entry.startswith("download-")
        ):
            shutil.rmtree(path, ignore_errors=True)
    return restored


@contextlib.contextmanager
def locked(staging):
    """The lock of the shared addons folder, without waiting: yields True
    when this process holds it, False when another one does."""
    os.makedirs(staging, exist_ok=True)
    handle = open(os.path.join(staging, LOCK_FILE), "a")  # noqa: SIM115 - closed below
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        handle.close()


class Swap:
    """Module folders swapped into the addons folder, undoable until
    `finish`."""

    def __init__(self, addons_dir, staging):
        self.addons_dir = addons_dir
        self.staging = staging
        self.placed = []  # (module, had an old folder)

    def place(self, modules, app=None, series=None):
        """modules: {name: (path, manifest, commit, "owner/repo")}; `app`
        placed them. Call with the lock held."""
        ensure_writable(self.addons_dir)
        os.makedirs(self.staging, exist_ok=True)
        recover(self.addons_dir, self.staging, downloads=False)
        for name, (path, _manifest, commit, repo) in modules.items():
            new = os.path.join(self.staging, name + NEW_SUFFIX)
            old = os.path.join(self.staging, name + OLD_SUFFIX)
            target = os.path.join(self.addons_dir, name)
            for leftover in (new, old):
                shutil.rmtree(leftover, ignore_errors=True)
            shutil.copytree(path, new, symlinks=False)
            with open(os.path.join(new, COMMIT_FILE), "w") as handle:
                handle.write(commit + "\n")
            with open(os.path.join(new, SOURCE_FILE), "w") as handle:
                json.dump(
                    {"repo": repo, "series": series, "app": app, "commit": commit},
                    handle,
                )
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


EXTENSION_SUFFIXES = (".py", ".pyc", ".so", ".pyd")


def provided(target):
    """The top-level modules the folder provides: packages, `.py` files and
    extension files (`_cffi_backend.cpython-312-x86_64-linux-gnu.so`)."""
    try:
        entries = os.listdir(target)
    except OSError:
        return []
    names = set()
    for entry in entries:
        if entry == "__pycache__" or entry.endswith((".dist-info", ".egg-info")):
            continue
        if os.path.isdir(os.path.join(target, entry)):
            name = entry
        elif entry.endswith(EXTENSION_SUFFIXES):
            name = entry.split(".", 1)[0]
        else:
            continue
        if name.isidentifier():
            names.add(name)
    return sorted(names)


def stale_imports(target, modules=None):
    """Top-level modules now in `target` that this process already imported
    from elsewhere."""
    modules = sys.modules if modules is None else modules
    own = os.path.realpath(target) + os.sep
    stale = []
    for name in provided(target):
        module = modules.get(name)
        where = getattr(module, "__file__", None) if module else None
        if where and not os.path.realpath(where).startswith(own):
            stale.append(name)
    return stale


def use_our_packages(target, modules=None):
    """Forget every top-level module (and its submodules) that `target`
    provides but this process imported from elsewhere: Odoo imports
    Debian's `typing_extensions`, `cryptography`, `OpenSSL`, `requests`...
    before any addon loads, so putting our folder first on sys.path alone
    would leave the old ones in use, also after a restart. Objects made with
    the old modules keep working. Returns the names forgotten."""
    modules = sys.modules if modules is None else modules
    names = stale_imports(target, modules)
    for name in names:
        for key in [k for k in modules if k == name or k.startswith(name + ".")]:
            del modules[key]
    if names:
        importlib.invalidate_caches()
        _logger.info(
            "[Apps] Python packages %s now load from %s.", ", ".join(names), target
        )
    return names


def pip_available():
    return importlib.util.find_spec("pip") is not None


def install_python(pins, target, run=None, lock=False):
    """pip install the pinned packages, as given, into `target` and put it
    first on sys.path. A pin may override a package Odoo already has: the
    platform tests its pins. Wheels only. With `lock` the lines are a full
    lock with hashes: pip installs exactly them (`--no-deps
    --require-hashes`, from a requirements file). Says so plainly when pip
    is missing or fails."""
    parsed = parse_lock(pins) if lock else parse_pins(pins)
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
        "--only-binary=:all:",
    ]
    requirements = None
    if lock:
        handle, requirements = tempfile.mkstemp(prefix="pan-apps-lock-", suffix=".txt")
        with os.fdopen(handle, "w") as file:
            file.write("".join(line + "\n" for _n, _v, line in parsed))
        command += ["--no-deps", "--require-hashes", "-r", requirements]
    else:
        command += [req for _n, _v, req in parsed]
    try:
        result = run(command, capture_output=True, text=True, timeout=PIP_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        raise SelfInstallError(f"pip did not run: {error}") from error
    finally:
        if requirements:
            with contextlib.suppress(OSError):
                os.remove(requirements)
    if result.returncode != 0:
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-3:]
        raise SelfInstallError(
            "pip could not install the app's Python packages: " + " ".join(tail)[:300]
        )
    put_first_on_path(target)
    importlib.invalidate_caches()
    use_our_packages(target)
    return [f"{name}=={version}" for name, version, _line in parsed]
