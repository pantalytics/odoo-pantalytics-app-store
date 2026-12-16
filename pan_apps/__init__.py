import logging
import os

from odoo import fields, release, tools

from . import (
    controllers,  # noqa: F401
    models,  # noqa: F401
)
from .models import fresh_code, self_install
from .models.ir_module_module import CATALOG_READ_PARAM

_logger = logging.getLogger(__name__)


def _addons_dir():
    return tools.config.addons_data_dir


def _at_load():
    """For every process that loads this module (see models/fresh_code.py
    and models/self_install.py): the registry build that loads new app
    code, and a swap a killed process left half done put right. The apps'
    Python packages are not touched here: they are active from Python's
    start, or not at all in this process. Never in the way of Odoo's
    start."""
    fresh_code.install(_addons_dir)
    try:
        stage = self_install.staging_dir(tools.config["data_dir"], release.series)
        if os.path.isdir(stage):
            with self_install.locked(stage) as held:
                if held:
                    self_install.recover(_addons_dir(), stage)
    except Exception:  # noqa: BLE001
        _logger.exception("[Apps] could not check for an interrupted swap")


# Odoo's own icon for the Apps tile, as base declares it.
APPS_ICON = "base,static/description/modules.png"
# Odoo's own text when Apps finds nothing, as base declares it.
APPS_HELP = (
    '<p class="o_view_nocontent_empty_folder">No module found!</p>'
    "<p>You should try other search criteria.</p>"
)


#: How long the catalog read at install may take: the install waits for it.
INSTALL_CATALOG_TIMEOUT = 5


def post_init_hook(env):
    """Read the public catalog once now, so Apps shows our cards from its
    first visit and not only after the cron's first run, a minute or more
    later. A platform that does not answer costs the install a few seconds
    and nothing else: the cron reads it then. Not in a test run, whose
    suite stands the platform in itself and must not fill its database
    from the live catalog."""
    if tools.config.get("test_enable"):
        return
    Module = env["ir.module.module"]
    try:
        with env.cr.savepoint():
            Module._pan_read_catalog(timeout=INSTALL_CATALOG_TIMEOUT)
    except Exception as error:  # noqa: BLE001 - logged, the cron tries again
        _logger.warning("[Apps] reading the catalog at install failed: %s", error)
        return
    env["ir.config_parameter"].sudo().set_param(
        CATALOG_READ_PARAM, fields.Datetime.to_string(fields.Datetime.now())
    )


def uninstall_hook(env):
    """Give the Apps tile Odoo's icon back, and Apps its own text when a
    search finds nothing: base's records keep the values this module
    wrote, and the icon and Find More Apps leave with the module."""
    menu = env.ref("base.menu_management", raise_if_not_found=False)
    if menu and (menu.web_icon or "").startswith("pan_apps,"):
        menu.web_icon = APPS_ICON
    apps = env.ref("base.open_module_tree", raise_if_not_found=False)
    if apps and "o_pan_apps_find_more" in (apps.help or ""):
        apps.help = APPS_HELP


_at_load()
