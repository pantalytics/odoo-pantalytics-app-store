# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every Odoo process loads the code now on disk when it builds a registry.

With workers, the process that installs or updates an app is one of many.
The others reload their registry when the database signals it, but two
caches of theirs would still hold the old state: Odoo's manifest cache
(`Manifest._get_manifest_from_addons`, which also remembers a module that
was not there) and the Python modules in `sys.modules`, which Odoo does not
import again. So `pan_apps` wraps `Registry.new` in every process: before a
registry is built it clears the manifest cache and forgets the Python of
every module we placed whose commit on disk (`.pan_commit`) is not the one
this process loaded (`LOADED`, filled when a placed module is first seen).

The wrap is idempotent and never breaks Odoo: anything going wrong in it is
logged and the registry is built as without it.
"""

import importlib
import logging
import os
import sys

from . import self_install

_logger = logging.getLogger(__name__)

# {module: commit} this process loaded (or saw on disk first).
LOADED = {}
MARK = "_pan_apps_fresh_code"


def purge_python(names, modules=None):
    """Forget the Python of these modules in this process, so the next
    registry build imports the code now on disk."""
    from odoo.http import Controller  # noqa: PLC0415
    from odoo.orm.models import MetaModel  # noqa: PLC0415

    modules = sys.modules if modules is None else modules
    for name in names:
        prefix = f"odoo.addons.{name}"
        for key in [k for k in modules if k == prefix or k.startswith(prefix + ".")]:
            del modules[key]
        MetaModel._module_to_models__.pop(name, None)
        Controller.children_classes.pop(name, None)


def stale(addons_dir, loaded=None, modules=None):
    """The modules we placed whose commit on disk is not the one this
    process loaded. A module seen for the first time is taken as loaded at
    its commit on disk. A module this process imported from another folder
    is not ours to forget."""
    loaded = LOADED if loaded is None else loaded
    modules = sys.modules if modules is None else modules
    own = os.path.realpath(addons_dir) + os.sep
    result = []
    for name, commit in sorted(self_install.placed_commits(addons_dir).items()):
        seen = loaded.get(name)
        loaded[name] = commit
        if seen is None or seen == commit:
            continue
        where = getattr(modules.get(f"odoo.addons.{name}"), "__file__", None)
        if where and not os.path.realpath(where).startswith(own):
            continue
        result.append(name)
    return result


def before_registry_build(addons_dir, loaded=None, modules=None):
    """What the wrap does before Odoo builds a registry. Returns the names
    it forgot."""
    import odoo.addons  # noqa: PLC0415
    from odoo.modules.module import Manifest  # noqa: PLC0415

    if os.path.isdir(addons_dir) and addons_dir not in odoo.addons.__path__:
        odoo.addons.__path__.append(addons_dir)
    names = stale(addons_dir, loaded=loaded, modules=modules)
    if names:
        _logger.info("[Apps] loading the new code of %s", ", ".join(names))
        purge_python(names, modules=modules)
    Manifest._get_manifest_from_addons.cache_clear()
    importlib.invalidate_caches()
    return names


def wrap(original, addons_dir):
    """`Registry.new`'s function, with `before_registry_build` first."""

    def new(cls, db_name, *args, **kwargs):
        try:
            with cls._lock:
                before_registry_build(addons_dir())
        except Exception:  # noqa: BLE001 - never in the way of Odoo's own start
            _logger.warning("[Apps] could not check for new app code", exc_info=True)
        return original(cls, db_name, *args, **kwargs)

    setattr(new, MARK, True)
    new.__wrapped__ = original
    new.__doc__ = original.__doc__
    return new


def install(addons_dir):
    """Wrap `Registry.new` once in this process. `addons_dir` is a function
    that gives the addons folder. Never raises."""
    try:
        from odoo.modules.registry import Registry  # noqa: PLC0415

        current = Registry.__dict__["new"]
        if not isinstance(current, classmethod):
            # Odoo 20's test cases put a function there that refuses to
            # build a registry: nothing to wrap.
            return False
        function = current.__func__
        if getattr(function, MARK, False):
            return False
        # What this process has loaded so far is what is on disk now.
        stale(addons_dir())
        Registry.new = classmethod(wrap(function, addons_dir))
        return True
    except Exception:  # noqa: BLE001 - never in the way of Odoo's own start
        _logger.exception("[Apps] could not wrap the registry build")
        return False
