# AI Pro's Python packages: pip runs apart from Odoo, then the card asks for
# a restart (the packages load at Python's start), and AI Pro waits.
record = module(AI)
settle(
    lambda: (
        record.pan_store_state == "failed"
        or "Restart Odoo" in (record.pan_store_error or "")
    ),
    rounds=60,
    pause=5,
)
print("  card:", record.pan_store_state, repr(record.pan_store_error))
check(record.pan_store_state == "installing", f"{AI} is still Installing")
check(
    record.pan_store_error
    == "Restart Odoo to finish installing AI Pro: its Python packages load at start.",
    "the card asks to restart Odoo",
)
check(record.state == "uninstalled", f"{AI} is not installed before the restart")
folder = python_folder()
check(
    folder is not None and folder.is_dir(),
    f"the .pth names the packages folder {folder}",
)
check(
    folder.parent == Path(config["data_dir"]) / "pan_apps_python" / SERIES,
    "in pan_apps_python",
)
check((folder / "pydantic_ai").is_dir(), "pip put pydantic_ai in it")
import sys  # noqa: E402

check(str(folder) not in sys.path, "a process started before the .pth does not use it")
check(
    Module._pan_queued().get(AI) == "install",
    "the install stays queued for after the restart",
)
done("verify_ai_restart")
