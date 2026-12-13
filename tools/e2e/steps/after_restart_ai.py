# E2E_EXPECT_SHA: the commit installed for AI Pro.
import importlib.metadata

expected = os.environ["E2E_EXPECT_SHA"]
folder = python_folder()
record = module(AI)
check(record.state == "installed", f"{AI} is still installed after the restart")
check(AI in env.registry._init_modules, f"{AI} is loaded in the registry")
check(pan_commit(AI) == expected, "the code on the volume is the installed commit")
check(loaded_from("pydantic_ai", folder), f"pydantic_ai imports, from {folder}")
from pydantic_ai.mcp import MCPToolset  # noqa: E402, F401

check(
    importlib.metadata.version("pydantic-ai-slim") == "2.31.1",
    "the pinned pydantic-ai-slim is the one Odoo sees",
)
for name in ("cryptography", "OpenSSL", "requests"):
    check(loaded_from(name, folder), f"{name} loads from the packages folder")
check(
    server_maps(folder), "the Odoo server process loaded compiled code from the folder"
)
done("after_restart_ai")
