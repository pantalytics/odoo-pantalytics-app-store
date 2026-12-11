# E2E_EXPECT_SHA: the commit the catalog names for AI Pro.
import re

expected = os.environ["E2E_EXPECT_SHA"]
record = module(AI)
settle(lambda: record.state == "installed" or record.pan_store_state == "failed")
check(
    not record.pan_store_error, f"its card shows no error ({record.pan_store_error!r})"
)
check(record.state == "installed", f"{AI} is installed (state {record.state})")
check(pan_commit(AI) == expected, f"its .pan_commit is {expected[:12]}")
check(addon_dir(AI).parent == DATA_ADDONS, f"Odoo loads it from {DATA_ADDONS}")
python = Path(config["data_dir"]) / "pan_apps_python" / SERIES
check(python.is_dir(), f"its packages folder is {python}")
dists = {}
for dist in python.glob("*.dist-info"):
    name, version = dist.name[: -len(".dist-info")].rsplit("-", 1)
    dists[re.sub(r"[-_.]+", "-", name).lower()] = version
for name, version in (
    ("pydantic-ai-slim", "2.31.1"),
    ("markdown2", "2.5.4"),
    ("cryptography", "51.0.1"),
    ("pyopenssl", "26.5.1"),
):
    check(dists.get(name) == version, f"{name}=={version} is in it ({dists.get(name)})")
check((python / "pydantic_ai").is_dir(), "pydantic_ai's code is in it")
done("verify_ai")
