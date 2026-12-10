from . import (
    controllers,  # noqa: F401
    models,  # noqa: F401
)


def uninstall_hook(env):
    """Uninstalling pan_apps ends the sharing: ask the platform to delete
    the shared usage counts while the key still works."""
    env["pan.apps.insights"].withdraw_before_disconnect()
