# E2E_EXPECT_SHA: the commit the catalog names for AI Pro. Runs after the
# restart: this process and the server started with the packages active.
import re
import sys

expected = os.environ["E2E_EXPECT_SHA"]
folder = python_folder()
packages = [i for i, p in enumerate(sys.path) if p.rstrip("/").endswith("-packages")]
check(
    folder is not None
    and str(folder) in sys.path
    and sys.path.index(str(folder)) < min(packages),
    f"{folder} is on sys.path before every site-packages folder",
)
record = module(AI)
settle(
    lambda: record.state == "installed" or record.pan_store_state == "failed", rounds=5
)
check(
    not record.pan_store_error, f"its card shows no error ({record.pan_store_error!r})"
)
check(record.state == "installed", f"{AI} is installed (state {record.state})")
check(record.pan_store_state == "installed", "its card says installed")
check(pan_commit(AI) == expected, f"its .pan_commit is {expected[:12]}")
check(addon_dir(AI).parent == DATA_ADDONS, f"Odoo loads it from {DATA_ADDONS}")
check(not Module._pan_queued(), "nothing is queued any more")
dists = {}
for dist in folder.glob("*.dist-info"):
    name, version = dist.name[: -len(".dist-info")].rsplit("-", 1)
    dists[re.sub(r"[-_.]+", "-", name).lower()] = version
for name, version in (
    ("pydantic-ai-slim", "2.31.1"),
    ("markdown2", "2.5.4"),
    ("cryptography", "51.0.1"),
    ("pyopenssl", "26.5.1"),
    ("requests", "2.34.2"),
):
    check(dists.get(name) == version, f"{name}=={version} is in it ({dists.get(name)})")
for name in (
    "cryptography",
    "OpenSSL",
    "requests",
    "urllib3",
    "certifi",
    "pydantic_ai",
    "typing_extensions",
):
    check(loaded_from(name, folder), f"{name} loads from the packages folder")
check(
    server_maps(folder), "the Odoo server process loaded compiled code from the folder"
)

# Odoo's own code runs on the same versions, from the start.
from cryptography.hazmat.primitives import serialization  # noqa: E402

from odoo.addons.base.models import ir_mail_server  # noqa: E402

check(
    ir_mail_server.load_pem_private_key is serialization.load_pem_private_key
    and loaded_from("cryptography.hazmat.primitives.serialization", folder),
    "ir_mail_server uses the folder's cryptography",
)
from odoo.addons.certificate.models import key as certificate_key  # noqa: E402

private = certificate_key.rsa.generate_private_key(public_exponent=65537, key_size=2048)
check(
    isinstance(private, certificate_key.rsa.RSAPrivateKey),
    "the certificate addon makes an RSA key",
)
ec_key = certificate_key.ec.generate_private_key(certificate_key.ec.SECP256R1())
check(ec_key.key_size == 256, "and an EC key")
import requests  # noqa: E402

try:
    answer = requests.get("https://pypi.org/simple/markdown2/", timeout=30)
    status = answer.status_code
except requests.RequestException as error:
    status = f"{type(error).__name__}: {error}"
check(status == 200, f"requests reaches https over the proxy ({status})")
try:
    requests.get(
        "https://codeload.github.com/no/such/zip/x", timeout=30
    ).raise_for_status()
except requests.HTTPError:
    print("  an HTTPError is caught as requests.HTTPError")
except requests.RequestException as error:
    print("  (no answer from GitHub:", error, ")")
from pydantic_ai.mcp import MCPToolset  # noqa: E402, F401

done("verify_ai")
