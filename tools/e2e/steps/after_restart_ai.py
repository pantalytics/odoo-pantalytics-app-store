# E2E_EXPECT_SHA: the commit installed for AI Pro.
import importlib.metadata

expected = os.environ["E2E_EXPECT_SHA"]
python = Path(config["data_dir"]) / "pan_apps_python" / SERIES
record = module(AI)
check(record.state == "installed", f"{AI} is still installed after the restart")
check(AI in env.registry._init_modules, f"{AI} is loaded in the registry")
check(pan_commit(AI) == expected, "the code on the volume is the installed commit")
import pydantic_ai  # noqa: E402
from pydantic_ai.mcp import MCPToolset  # noqa: E402, F401

check(
    Path(pydantic_ai.__file__).is_relative_to(python),
    f"pydantic_ai imports, from {python}",
)
check(
    importlib.metadata.version("pydantic-ai-slim") == "2.31.1",
    "the pinned pydantic-ai-slim is the one Odoo sees",
)
import cryptography  # noqa: E402
import OpenSSL  # noqa: E402

print("  cryptography", cryptography.__version__, "from", cryptography.__file__)
print("  pyOpenSSL", OpenSSL.__version__, "from", OpenSSL.__file__)
done("after_restart_ai")
