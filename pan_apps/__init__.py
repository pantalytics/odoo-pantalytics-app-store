from odoo import release, tools

from . import (
    controllers,  # noqa: F401
    models,  # noqa: F401
)
from .models.self_install import add_python_path

# The Python packages an app installed (see models/self_install.py), for
# every worker that loads this module.
add_python_path(tools.config["data_dir"], release.series)
