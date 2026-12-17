# SPDX-License-Identifier: LGPL-3.0-or-later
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

**Python packages.** Only a full lock (`python_lock`: every package and
every dependency `name==version` with its hashes): pip `--target` puts
what it installs first on sys.path, so an unpinned dependency would
override Odoo's own. Installed by pip, `--no-deps --require-hashes`,
wheels only, into a folder per set of packages
(`<data_dir>/pan_apps_python/<series>/<key>`). One set per data_dir and
series, the union of the locks of every app with packages installed or
queued on the server (`union_lock`; each database writes down what its
apps need, `write_wanted`); two apps that pin one package at different
versions cannot share it, and the second is refused. pip runs in a
process of its own, detached from Odoo's (`start_pip`): Odoo's time
limits on a cron worker do not stop it, and later cron runs read its
result (`pip_status`). The set overrides Odoo's own packages (AI Pro pins
a newer `cryptography` and `pyOpenSSL`), so it must be active before Odoo
imports anything: a `.pth` file in the Odoo user's site-packages
(`write_pth`) puts the folder first on sys.path when Python starts. A
running process never switches packages; Odoo is restarted, and the app
installs once the packages are active in the process that installs it
(`packages_active`).

**Whose `.pth`.** The user's site-packages is read by every Python process
of that OS user: other Odoo instances, other scripts. So there is one
`.pth` per data_dir (`pan_apps-<series>-<hash of the data_dir>.pth`), and
its line acts only in an Odoo server of that data_dir (`PTH_HELPER`,
written next to it as `pan_apps_pth.py`): the process runs `odoo`,
`odoo-bin` or `python -m odoo`, and the data_dir Odoo will use, read from
its command line (`-D`/`--data-dir`, `-c`/`--config`), `ODOO_RC` or
`~/.odoorc` and Odoo's default (`~/.local/share/Odoo`), is the one in the
file's name. When the data_dir cannot be told (an unreadable config
file), the line acts: a single instance is the common case. The Odoo that
writes the `.pth` checks it would act in its own process (`pth_applies`);
when it would not, the card asks for PYTHONPATH instead.
"""

import ast
import contextlib
import fcntl
import hashlib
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
#: On the app's card when the archive did not come: the reason is logged.
NO_DOWNLOAD = (
    "This Odoo could not download the app from GitHub. "
    "Check that it can reach github.com, then try again."
)
#: GitHub answered, but not with the archive: no such version, or no access.
#: The network is fine, so the sentence does not send anyone to check it.
NOT_ON_GITHUB = "GitHub does not have this version of the app. Try again later."
PIP_TIMEOUT = 900
COMMIT_FILE = ".pan_commit"
SOURCE_FILE = ".pan_source"
LOCK_FILE = ".lock"
# The GitHub owners whose repositories this Odoo takes code from.
ALLOWED_OWNERS = ("pantalytics", "OCA")
NEW_SUFFIX = ".pan_new"
OLD_SUFFIX = ".pan_old"
DROP_SUFFIX = ".pan_drop"

REPO_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$"
)
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
MODULE_RE = re.compile(r"^\w{1,256}$")
LOCK_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[A-Za-z0-9._,-]+\])?==([A-Za-z0-9][A-Za-z0-9._+!-]*)"
    r"(?: --hash=sha256:[0-9a-f]{64})+$"
)
HASH_RE = re.compile(r"--hash=sha256:([0-9a-f]{64})")


class SelfInstallError(Exception):
    """Something the person can read on the app's card."""


# ---- who else uses the data_dir ----------------------------------------


def filestore_databases(data_dir, dbname):
    """The other databases with a filestore in this data_dir: an Odoo that
    runs one of them has our addons folder on its path. Odoo makes
    `filestore/<database>` when it creates a database. A folder left by a
    database that is gone counts too: from here they look the same. Raises
    OSError when the folder cannot be read."""
    root = os.path.join(data_dir, "filestore")
    try:
        names = os.listdir(root)
    except FileNotFoundError:
        return []
    return sorted(
        name
        for name in names
        if name not in (dbname, "lost+found")
        and not name.startswith(".")
        and os.path.isdir(os.path.join(root, name))
    )


# ---- where things go ---------------------------------------------------


def staging_dir(data_dir, series):
    return os.path.join(data_dir, "pan_apps_staging", series)


def python_dir(data_dir, series):
    return os.path.join(data_dir, "pan_apps_python", series)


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
    hashed lock. Only a lock is installed (see the module's doc)."""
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
        _logger.warning("[Apps] downloading %s/%s failed: %s", owner, repo, error)
        raise SelfInstallError(NO_DOWNLOAD) from error
    with response:
        if response.status_code != 200:
            _logger.warning(
                "[Apps] GitHub answered HTTP %s for %s/%s at %s",
                response.status_code,
                owner,
                repo,
                commit,
            )
            raise SelfInstallError(NOT_ON_GITHUB)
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
        elif entry.endswith((NEW_SUFFIX, DROP_SUFFIX)) or (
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


def drop_copies(addons_dir, staging, names):
    """Take these module folders out of the addons folder: each is moved to
    the staging folder in one rename (`.pan_drop`, which `recover` removes
    when a process stops in between), then deleted. Call with the lock
    held. Returns the names taken out."""
    os.makedirs(staging, exist_ok=True)
    dropped = []
    for name in names:
        target = os.path.join(addons_dir, name)
        if not MODULE_RE.match(name) or not os.path.isdir(target):
            continue
        gone = os.path.join(staging, name + DROP_SUFFIX)
        shutil.rmtree(gone, ignore_errors=True)
        try:
            os.replace(target, gone)
        except OSError as error:
            _logger.warning("[Apps] could not take %s out: %s", name, error)
            continue
        shutil.rmtree(gone, ignore_errors=True)
        dropped.append(name)
    return dropped


def workdir(staging):
    os.makedirs(staging, exist_ok=True)
    return tempfile.mkdtemp(prefix="download-", dir=staging)


# ---- Python packages ---------------------------------------------------
#
# Never swapped into a running process: Odoo imported `cryptography`,
# `requests`... long before any addon loads, and its own modules keep those
# objects. A package folder is made active from the interpreter's start,
# before Odoo imports anything, by a `.pth` file in the Odoo user's
# site-packages; until Odoo restarts, the app waits.

EXTENSION_SUFFIXES = (".py", ".pyc", ".so", ".pyd")
LOCK_MARK = ".pan_lock"
PTH_NAME = "pan_apps-{series}-{data}.pth"
PIP_JOB_PREFIX = "pip-"
PIP_LOG = "pip.log"
PIP_EXIT = "exit"
PIP_PID = "pid"
PIP_TARGET = "target"
PIP_REQUIREMENTS = "requirements.txt"
KEY_RE = re.compile(r"^[0-9a-f]{16}$")
# Popen objects of the pip runs this process started, polled so a finished
# one is reaped.
RUNNING = {}

# Runs detached from Odoo (`start_pip`): pip with a time limit, its output
# in the job's log and its exit code in a marker file, written last.
PIP_RUNNER = """
import os, subprocess, sys
job, timeout, command = sys.argv[1], int(sys.argv[2]), sys.argv[3:]
with open(os.path.join(job, "pip.log"), "wb") as log:
    try:
        code = subprocess.run(
            command, stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, timeout=timeout,
        ).returncode
    except subprocess.TimeoutExpired:
        log.write(b"pip took too long and was stopped.\\n")
        code = 124
    except OSError as error:
        log.write(f"pip did not run: {error}\\n".encode())
        code = 127
with open(os.path.join(job, "exit.tmp"), "w") as handle:
    handle.write(str(code))
os.replace(os.path.join(job, "exit.tmp"), os.path.join(job, "exit"))
"""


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


def _normal(name):
    """A package's name as pip compares it (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def union_lock(label, parsed, others):
    """One lock of the app's packages (`parsed`, from `parse_lock`) and
    those of the other apps on this server. `others`: [(app, parsed,
    firm)] in the order they count. A package pinned at another version
    than the app's: refused for the app when the other is `firm` (installed
    on this server); a queued one is left out (it is refused at its turn).
    Two apps at one version share it, their hashes together. Returns
    [(name, version, line)] by name."""
    packages = {}  # normal name: [name, version, extras, hashes, app]

    def add(app, items):
        for name, version, line in items:
            match = LOCK_RE.match(line)
            extras = match.group(2)[1:-1].split(",") if match.group(2) else []
            entry = packages.setdefault(_normal(name), [name, version, set(), [], app])
            entry[2].update(extra for extra in extras if extra)
            entry[3].extend(h for h in HASH_RE.findall(line) if h not in entry[3])

    add(None, parsed)
    for app, items, firm in others:
        clash = next(
            (
                (name, version, packages[_normal(name)])
                for name, version, _line in items
                if _normal(name) in packages and packages[_normal(name)][1] != version
            ),
            None,
        )
        if not clash:
            add(app, items)
            continue
        name, version, entry = clash
        if firm and entry[4] is None:
            raise SelfInstallError(
                f"{label} needs {entry[0]}=={entry[1]}, and {app}, installed on this server, "
                f"needs {name}=={version}. The apps of one server share one set of Python "
                f"packages, so {label} cannot be installed next to {app}."
            )
        _logger.warning(
            "[Apps] the Python packages of %s are left out of the set: %s==%s clashes with %s==%s of %s.",
            app,
            name,
            version,
            entry[0],
            entry[1],
            entry[4] or label,
        )
    result = []
    for _key, (name, version, extras, hashes, _app) in sorted(packages.items()):
        line = name + (f"[{','.join(sorted(extras))}]" if extras else "")
        line += f"=={version}" + "".join(f" --hash=sha256:{h}" for h in hashes)
        result.append((name, version, line))
    return result


def lock_key(parsed):
    """A short name for exactly this set of packages: each set gets a folder
    of its own, so a new set never changes files a running Odoo uses."""
    text = "lock\n" + "\n".join(sorted(line for _n, _v, line in parsed))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def packages_dir(data_dir, series, key):
    """`<data_dir>/pan_apps_python/<series>/<key>`: one set of packages."""
    return os.path.join(python_dir(data_dir, series), key)


# What the apps of each database need: `<python_dir>/wanted/<db>.json`,
# {"database": name, "apps": {module: [lock lines]}}. The set of a server
# is the union of them all.
WANTED_DIR = "wanted"
DB_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")


def wanted_path(data_dir, series, dbname):
    name = (
        dbname
        if DB_FILE_RE.match(dbname or "")
        else "db-" + hashlib.sha256((dbname or "").encode()).hexdigest()[:16]
    )
    return os.path.join(python_dir(data_dir, series), WANTED_DIR, name + ".json")


def read_wanted(data_dir, series):
    """[(database, {app: [lock lines]})] of the databases of this server,
    the one written last first."""
    folder = os.path.join(python_dir(data_dir, series), WANTED_DIR)
    try:
        entries = os.listdir(folder)
    except OSError:
        return []
    found = []
    for entry in entries:
        if not entry.endswith(".json"):
            continue
        path = os.path.join(folder, entry)
        try:
            with open(path) as handle:
                value = json.load(handle)
            when = os.path.getmtime(path)
        except (OSError, ValueError):
            continue
        apps = value.get("apps") if isinstance(value, dict) else None
        if not isinstance(apps, dict):
            continue
        apps = {
            app: lines
            for app, lines in apps.items()
            if isinstance(app, str) and isinstance(lines, list)
        }
        found.append((when, str(value.get("database")), apps))
    found.sort(key=lambda item: -item[0])
    return [(database, apps) for _when, database, apps in found]


def write_wanted(data_dir, series, dbname, apps):
    """Write down what the apps of this database need (none: the file
    goes)."""
    path = wanted_path(data_dir, series, dbname)
    if not apps:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
        return path
    value = {"database": dbname, "apps": {app: list(apps[app]) for app in sorted(apps)}}
    try:
        with open(path) as handle:
            if json.load(handle) == value:
                return path
    except (OSError, ValueError):
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w") as handle:
        json.dump(value, handle)
    os.replace(path + ".tmp", path)
    return path


def packages_installed(folder):
    """pip finished installing into this folder."""
    return os.path.isfile(os.path.join(folder, LOCK_MARK))


def packages_active(folder, path=None, modules=None):
    """This process uses the folder: it is on sys.path, and every module of
    it this process imported came from it (it was there before Odoo started
    importing)."""
    path = sys.path if path is None else path
    modules = sys.modules if modules is None else modules
    if not packages_installed(folder):
        return False
    real = os.path.realpath(folder)
    if real not in {os.path.realpath(entry) for entry in path if entry}:
        return False
    own = real + os.sep
    for name in provided(folder):
        where = getattr(modules.get(name), "__file__", None)
        if where and not os.path.realpath(where).startswith(own):
            return False
    return True


def user_site():
    """(the Odoo user's site-packages folder, None), or (None, why Python
    does not read it at start)."""
    import site  # noqa: PLC0415

    if os.environ.get("PYTHONNOUSERSITE"):
        return None, "PYTHONNOUSERSITE is set for Odoo"
    if not site.ENABLE_USER_SITE or sys.flags.no_user_site:
        return None, "Python does not read the user site-packages for Odoo"
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return None, "Odoo runs as root"
    try:
        return site.getusersitepackages(), None
    except Exception as error:  # noqa: BLE001 - said on the card
        return None, f"Python has no user site-packages here ({error})"


# The module the `.pth` lines import, written next to them in the user's
# site-packages. Standalone (Python's start, before anything else) and it
# never raises. `applies` is also what `pth_applies` runs in Odoo.
PTH_HELPER = '''\
"""Written by the Odoo module pan_apps. Its .pth files in this folder call
`activate`: the Python packages of the apps pan_apps installed go first on
sys.path, in an Odoo server whose data_dir is the one they belong to, and in
no other process."""

import configparser
import os
import sys

SCRIPTS = ("odoo", "odoo-bin")


def _command(argv):
    """(what Python runs: a script, "-m <module>" or "-c", its arguments)."""
    index = 1
    while index < len(argv):
        arg = argv[index]
        if arg == "-m":
            module = argv[index + 1] if index + 1 < len(argv) else ""
            return "-m " + module, argv[index + 2 :]
        if arg == "-c":
            return "-c", []
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            index += 2
        elif arg.startswith("-") and arg != "-":
            index += 1
        else:
            return arg, argv[index + 1 :]
    return "", []


def _argv():
    return list(getattr(sys, "orig_argv", None) or [sys.executable, *sys.argv])


def is_odoo(argv):
    """The process is Odoo: `odoo`, `odoo-bin` or `python -m odoo` (whose
    own processes, gevent, run odoo/__main__.py)."""
    command, _args = _command(argv)
    if command.startswith("-m "):
        return command[3:] == "odoo"
    path = command.replace(os.sep, "/")
    return os.path.basename(path) in SCRIPTS or path.endswith("odoo/__main__.py")


def _option(args, short, long):
    """The value of the last `-x V`, `-xV`, `--long V` or `--long=V`."""
    value = None
    for index, arg in enumerate(args):
        if arg in (short, long):
            if index + 1 < len(args):
                value = args[index + 1]
        elif arg.startswith(long + "="):
            value = arg[len(long) + 1 :]
        elif arg.startswith(short) and not arg.startswith("--") and len(arg) > 2:
            value = arg[2:]
    return value


def data_dir(argv, environ):
    """The data_dir Odoo started with this command line uses, as Odoo finds
    it, or None when it cannot be told."""
    _command_, args = _command(argv)
    value = _option(args, "-D", "--data-dir")
    if value is None:
        config = (
            _option(args, "-c", "--config")
            or environ.get("ODOO_RC")
            or environ.get("OPENERP_SERVER")
        )
        if not config:
            for name in ("~/.odoorc", "~/.openerp_serverrc"):
                if os.path.isfile(os.path.expanduser(name)):
                    config = name
                    break
        config = config and os.path.expanduser(config)
        if config and os.path.exists(config):
            parser = configparser.RawConfigParser()
            try:
                with open(config) as handle:
                    parser.read_file(handle)
            except (OSError, ValueError, configparser.Error):
                return None
            if parser.has_option("options", "data_dir"):
                value = parser.get("options", "data_dir").strip()
                if not value or value in ("False", "None"):
                    return None
    if value is None:
        if os.path.isdir(os.path.expanduser("~")):
            share = environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
            value = os.path.join(share, "Odoo")
        else:
            value = "/var/lib/Odoo"
    return os.path.realpath(os.path.expanduser(value))


def applies(folder_data_dir, argv=None, environ=None):
    """This process is an Odoo server of that data_dir (or of a data_dir
    that cannot be told)."""
    argv = _argv() if argv is None else argv
    environ = os.environ if environ is None else environ
    if not is_odoo(argv):
        return False
    found = data_dir(argv, environ)
    return found is None or found == os.path.realpath(folder_data_dir)


def activate(folder, folder_data_dir):
    try:
        if os.path.isdir(folder) and folder not in sys.path and applies(folder_data_dir):
            sys.path.insert(0, folder)
    except Exception:
        pass
'''
PTH_MODULE = "pan_apps_pth"


def pth_helper():
    """`PTH_HELPER` as a namespace, for this process."""
    namespace = {"__name__": PTH_MODULE}
    exec(compile(PTH_HELPER, PTH_MODULE + ".py", "exec"), namespace)  # noqa: S102 - our own constant
    return namespace


def pth_applies(data_dir):
    """The `.pth` of this data_dir would put its folder on sys.path in this
    process, once restarted the same way."""
    try:
        return bool(pth_helper()["applies"](data_dir))
    except Exception:  # noqa: BLE001 - it would not act either
        return False


def pth_path(site_dir, series, data_dir):
    """`pan_apps-<series>-<hash of the data_dir>.pth`: one per data_dir."""
    digest = hashlib.sha256(os.path.realpath(data_dir).encode()).hexdigest()[:12]
    return os.path.join(site_dir, PTH_NAME.format(series=series, data=digest))


def pth_line(folder, data_dir):
    """One line Python's site module runs at start (a `.pth` line that
    starts with `import`): `activate` of the helper, which never raises,
    inside a try for a helper that is gone."""
    code = (
        f"try:\n from {PTH_MODULE} import activate\n"
        f" activate({folder!r}, {os.path.realpath(data_dir)!r})\n"
        "except Exception:\n pass\n"
    )
    return f"import sys; exec({code!r})\n"


def pth_folder(site_dir, series, data_dir):
    """The package folder the `.pth` of this data_dir names, or None."""
    try:
        with open(pth_path(site_dir, series, data_dir)) as handle:
            outer = ast.parse(handle.read())
        code = outer.body[1].value.args[0].value
        for node in ast.walk(ast.parse(code)):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "activate"
            ):
                return node.args[0].value
    except (OSError, SyntaxError, ValueError, AttributeError, IndexError):
        pass
    return None


def _write(path, text):
    temporary = path + ".tmp"
    with open(temporary, "w") as handle:
        handle.write(text)
    os.replace(temporary, path)


def write_pth(site_dir, series, data_dir, folder):
    """The `.pth` that makes `folder` active at the next start of the Odoo
    of this data_dir, and the helper it imports."""
    try:
        os.makedirs(site_dir, exist_ok=True)
        helper = os.path.join(site_dir, PTH_MODULE + ".py")
        try:
            with open(helper) as handle:
                current = handle.read()
        except OSError:
            current = None
        if current != PTH_HELPER:
            _write(helper, PTH_HELPER)
        target = pth_path(site_dir, series, data_dir)
        _write(target, pth_line(folder, data_dir))
        _remove_legacy_pth(site_dir, series, data_dir)
    except OSError as error:
        raise SelfInstallError(
            f"Odoo cannot write {site_dir}, where Python finds what to load at start: {error}"
        ) from error
    return target


def _remove_legacy_pth(site_dir, series, data_dir):
    """The one `.pth` per series an earlier pan_apps wrote, when it names a
    folder of this data_dir."""
    legacy = os.path.join(site_dir, f"pan_apps-{series}.pth")
    try:
        with open(legacy) as handle:
            if python_dir(data_dir, series) in handle.read():
                os.remove(legacy)
                return True
    except OSError:
        pass
    return False


def remove_pth(site_dir, series, data_dir):
    """Take the `.pth` of this data_dir away (and the helper, once no `.pth`
    of ours is left). True when there was one."""
    removed = _remove_legacy_pth(site_dir, series, data_dir)
    try:
        os.remove(pth_path(site_dir, series, data_dir))
        removed = True
    except OSError:
        pass
    try:
        left = [
            name
            for name in os.listdir(site_dir)
            if name.startswith("pan_apps-") and name.endswith(".pth")
        ]
    except OSError:
        left = True
    if not left:
        with contextlib.suppress(OSError):
            os.remove(os.path.join(site_dir, PTH_MODULE + ".py"))
    return removed


def referenced_sets(data_dir, series, site_dir=None, path=None):
    """The keys of the package sets still in use: on this process's
    sys.path, and the one the `.pth` names for the next start."""
    root = os.path.realpath(python_dir(data_dir, series))
    folders = list(sys.path if path is None else path)
    if site_dir:
        folders.append(pth_folder(site_dir, series, data_dir))
    keys = set()
    for folder in folders:
        if not folder:
            continue
        real = os.path.realpath(folder)
        if os.path.dirname(real) == root and KEY_RE.match(os.path.basename(real)):
            keys.add(os.path.basename(real))
    return keys


def remove_other_sets(data_dir, series, keep):
    """Package sets of this series other than those in `keep` (see
    `referenced_sets`): no process uses them."""
    keep = set(keep)
    root = python_dir(data_dir, series)
    try:
        entries = os.listdir(root)
    except OSError:
        return []
    removed = []
    for entry in entries:
        name = entry[: -len(NEW_SUFFIX)] if entry.endswith(NEW_SUFFIX) else entry
        if KEY_RE.match(name) and entry not in keep:
            shutil.rmtree(os.path.join(root, entry), ignore_errors=True)
            removed.append(entry)
    return sorted(removed)


def pip_available():
    return importlib.util.find_spec("pip") is not None


def pip_command(target, requirements):
    """pip into `target`, exactly the lock in the requirements file:
    `--no-deps --require-hashes`, wheels only. `-I`: pip does not see the
    Odoo user's site-packages, so not our own folders either."""
    return [
        sys.executable,
        "-I",
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--upgrade",
        "--target",
        target,
        "--only-binary=:all:",
        "--no-deps",
        "--require-hashes",
        "-r",
        requirements,
    ]


def pip_job(staging, key):
    return os.path.join(staging, PIP_JOB_PREFIX + key)


def start_pip(parsed, job, popen=None):
    """pip in a process of its own, detached from Odoo's: no time limit of
    Odoo's stops it half way. Its output goes to `<job>/pip.log`, its exit
    code to `<job>/exit` when it is done (see `pip_status`)."""
    shutil.rmtree(job, ignore_errors=True)
    os.makedirs(job)
    requirements = os.path.join(job, PIP_REQUIREMENTS)
    with open(requirements, "w") as handle:
        handle.write("".join(line + "\n" for _n, _v, line in parsed))
    target = os.path.join(job, PIP_TARGET)
    command = pip_command(target, requirements)
    popen = popen or subprocess.Popen
    try:
        process = popen(
            [sys.executable, "-I", "-c", PIP_RUNNER, job, str(PIP_TIMEOUT), *command],
            cwd=job,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as error:
        raise SelfInstallError(f"pip did not run: {error}") from error
    RUNNING[job] = process
    with open(os.path.join(job, PIP_PID), "w") as handle:
        handle.write(str(process.pid))
    return command


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().split(") ", 1)[1][:1] != "Z"
    except (OSError, IndexError):
        return True


def pip_status(job):
    """("none" | "running" | "done" | "failed", pip's last lines)."""
    process = RUNNING.get(job)
    if process is not None and process.poll() is not None:
        RUNNING.pop(job, None)
    try:
        with open(os.path.join(job, PIP_EXIT)) as handle:
            code = handle.read().strip()
    except OSError:
        code = None
    if code is not None:
        if code == "0":
            return "done", ""
        try:
            with open(os.path.join(job, PIP_LOG), errors="replace") as handle:
                lines = handle.read().strip().splitlines()
        except OSError:
            lines = []
        return "failed", " ".join(lines[-3:])[:300] or f"exit code {code}"
    try:
        with open(os.path.join(job, PIP_PID)) as handle:
            pid = int(handle.read().strip())
    except (OSError, ValueError):
        return (
            ("failed", "pip stopped without a result")
            if os.path.isdir(job)
            else ("none", "")
        )
    if _alive(pid):
        return "running", ""
    return "failed", "pip stopped without a result"


def finish_pip(job, folder, parsed):
    """Move what pip installed to the set's folder and mark it complete."""
    target = os.path.join(job, PIP_TARGET)
    os.makedirs(os.path.dirname(folder), exist_ok=True)
    shutil.rmtree(folder, ignore_errors=True)
    shutil.move(target, folder)
    with open(os.path.join(folder, LOCK_MARK), "w") as handle:
        handle.write("".join(line + "\n" for _n, _v, line in parsed))
    shutil.rmtree(job, ignore_errors=True)
    return folder
