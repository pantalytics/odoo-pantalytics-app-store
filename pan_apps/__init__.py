import logging
import os

from odoo import release, tools

from . import (
    controllers,  # noqa: F401
    models,  # noqa: F401
)
from .models import fresh_code, self_install

_logger = logging.getLogger(__name__)


def _addons_dir():
    return tools.config.addons_data_dir


def _at_load():
    """For every process that loads this module (see models/self_install.py
    and models/fresh_code.py): the Python packages an app installed, the
    registry build that loads new app code, and a swap a killed process
    left half done put right. Never in the way of Odoo's start."""
    try:
        self_install.add_python_path(tools.config["data_dir"], release.series)
    except Exception:  # noqa: BLE001
        _logger.exception("[Apps] could not add the apps' Python packages")
    fresh_code.install(_addons_dir)
    try:
        stage = self_install.staging_dir(tools.config["data_dir"], release.series)
        if os.path.isdir(stage):
            with self_install.locked(stage) as held:
                if held:
                    self_install.recover(_addons_dir(), stage)
    except Exception:  # noqa: BLE001
        _logger.exception("[Apps] could not check for an interrupted swap")


_at_load()
