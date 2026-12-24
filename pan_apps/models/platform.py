# SPDX-License-Identifier: LGPL-3.0-or-later
"""Where the Pantalytics platform is, the key it signs with, and the one
POST every call makes. Pure: no model, no environment of Odoo's.

The platform side is `mcp_server_odoo_admin/apps/pan_apps.py` in
pantalytics/odoo-mcp-pro-admin. The agent on this server is never called:
this module holds no credential of it.
"""

import base64
import ipaddress
import json
import logging
import os
import re
from datetime import UTC, datetime
from urllib.parse import urlparse

import requests

_logger = logging.getLogger(__name__)

SERVER_URL = "https://mcp.pantalytics.com"
# The verifying half of the key Pantalytics signs entitlements with, the one
# every paired app pins. It can only check a signature.
PUBLIC_KEY = "ZWLGGpks2iRjFguGsGlhpDl64ekFiDCM7L/O/g3xK/8="

ENV_URL = "PAN_APPS_SERVER_URL"
ENV_PUBLIC_KEY = "PAN_APPS_PUBLIC_KEY"

LINK_PREFIX = "/api/v1/apps/link"
# Disconnect: the platform revokes this Odoo's key (POST {db_uuid}).
LINK_END_PATH = LINK_PREFIX + "/end"
HEARTBEAT_PATH = "/api/v1/apps/heartbeat"
STATE_PATH = "/api/v1/apps/state"
# Our apps for anyone, no key: what Apps shows before the Odoo is connected.
CATALOG_PATH = "/api/v1/apps/catalog"
INSTALL_PATH = "/api/v1/apps/install"
UPDATE_PATH = "/api/v1/apps/update"
AUTO_UPDATE_PATH = "/api/v1/apps/auto_update"
# The anonymous count of installs and updates, no key.
PING_PATH = "/api/v1/apps/ping"
IDEAS_LIST_PATH = "/api/v1/apps/ideas/list"
IDEAS_GET_PATH = "/api/v1/apps/ideas/get"
IDEAS_PROPOSE_PATH = "/api/v1/apps/ideas/propose"
IDEAS_VOTE_PATH = "/api/v1/apps/ideas/vote"
# The open store: any module, from any source (GET, the fields in the query).
SEARCH_PATH = "/api/v1/apps/search"
# What installing one module the store found takes (repositories, modules,
# blockers), and the install itself, on an Odoo Pantalytics hosts.
STORE_PLAN_PATH = "/api/v1/apps/store/plan"
STORE_INSTALL_PATH = "/api/v1/apps/store/install"
# How the host's install of one module goes (GET): attaching, failed, done
# or none, with the reason of a failure.
STORE_STATUS_PATH = "/api/v1/apps/store/status"
# Put a GitHub repository on this Odoo (Apps > Add from GitHub): the host
# adds its code, Apps installs its modules.
REPO_ADD_PATH = "/api/v1/apps/repo/add"
# The branches of that repository, to choose one from first.
REPO_BRANCHES_PATH = "/api/v1/apps/repo/branches"
# Asked while the address is typed: a slow answer only means no list.
REPO_BRANCHES_TIMEOUT = 10
# One administrator's own Pantalytics Account (Preferences, tab
# Pantalytics): the same device flow as the pairing, then a person key.
PERSON_START_PATH = "/api/v1/apps/person/start"
PERSON_POLL_PATH = "/api/v1/apps/person/poll"
PERSON_SIGN_OUT_PATH = "/api/v1/apps/person/sign_out"
#: The header that names the person a call is made for, beside the
#: installation key. An unknown or revoked person key is ignored by the
#: platform, never a refusal.
PERSON_HEADER = "X-Pantalytics-Person"
#: Where this Odoo runs, said once its database was restored elsewhere and on
#: Disconnect (link_address.py).
ADDRESS_HEADER = "X-Pantalytics-Odoo-Url"
TIMEOUT = 20
#: Disconnect waits this long for the platform, then disconnects here only.
END_TIMEOUT = 10
#: The platform's floor between two polls of one pairing or sign-in
#: (POLL_INTERVAL in odoo-mcp-pro-admin's apps/pairing.py): a poll inside
#: it is answered `too_soon`.
POLL_FLOOR_SECONDS = 5
# The install waits for the host to attach the code: longer than any other
# call.
STORE_INSTALL_TIMEOUT = 90
# The screen polls while it waits: a slow answer only delays the next look.
STORE_STATUS_TIMEOUT = 10
#: What a person reads when Pantalytics could not be reached or did not
#: answer in time. What went wrong is in the log, never on the screen.
NO_ANSWER = "Pantalytics did not answer. Try again in a few minutes."


class PlatformError(Exception):
    """The platform could not be asked: a wrong stand-in address, or no
    answer at all. The text says which, for the person reading Settings."""


class PlatformTimeout(PlatformError):
    """The request went out but no answer came in time: the platform may
    be doing what it was asked."""


def _local(host):
    if host in ("localhost", "host.docker.internal"):
        return True
    try:
        address = ipaddress.ip_address(host or "")
    except ValueError:
        return False
    return address.is_loopback or address.is_private


# One or more parts of plain characters, each after a single slash.
PATH = re.compile(r"(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)+")


def server_url():
    """Pantalytics, or a stand-in a test names in the environment. A
    stand-in is announced on every call so it never passes unnoticed, and
    must be https unless it is this machine or a private address."""
    override = (os.environ.get(ENV_URL) or "").strip()
    if not override:
        return SERVER_URL
    parsed = urlparse(override)
    if parsed.scheme not in ("http", "https") or (
        parsed.scheme == "http" and not _local(parsed.hostname)
    ):
        raise PlatformError(
            f"{ENV_URL} must be an https URL (http only for a local address); "
            f"it is {override!r}."
        )
    _logger.warning(
        "[Apps] the platform is %s, not Pantalytics (%s)", override, ENV_URL
    )
    return override.rstrip("/")


def public_key():
    override = (os.environ.get(ENV_PUBLIC_KEY) or "").strip()
    if not override:
        return PUBLIC_KEY
    _logger.warning("[Apps] entitlements are checked against %s", ENV_PUBLIC_KEY)
    return override


def expires(answer):
    """A start answer's `expires_at` as a naive UTC datetime, or False when
    it has none this Odoo can read: then the page is never opened again."""
    from datetime import datetime, timezone

    value = answer.get("expires_at") if isinstance(answer, dict) else None
    if not isinstance(value, str):
        return False
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _checked(path):
    """`path` when it can only be a path on the platform: glued to the
    address, anything else could name another host, and the key with it."""
    if not isinstance(path, str) or not PATH.fullmatch(path):
        raise PlatformError("Not a path on Pantalytics.")
    return path


def call(
    path, body, key=None, method="POST", timeout=TIMEOUT, person=None, address=None
):
    """(status code, JSON body) of one call. Never follows a redirect: the
    key goes to the platform's address and nowhere else. A GET has no body:
    its fields travel in the query string. `person`, a person key, names
    the administrator the call is made for (PERSON_HEADER); `address`, where
    this Odoo runs (ADDRESS_HEADER)."""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    if person:
        headers[PERSON_HEADER] = person
    if address:
        headers[ADDRESS_HEADER] = address
    get = method == "GET"
    try:
        response = requests.request(
            method,
            server_url() + _checked(path),
            json=None if get else body,
            params=body if get else None,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.ReadTimeout as error:
        _logger.warning("[Apps] no answer in %ss from %s: %s", timeout, path, error)
        raise PlatformTimeout(NO_ANSWER) from error
    except requests.RequestException as error:
        _logger.warning("[Apps] could not reach %s: %s", path, error)
        raise PlatformError(NO_ANSWER) from error
    try:
        answer = response.json()
    except ValueError:
        answer = {}
    return response.status_code, answer if isinstance(answer, dict) else {}


def canonical_json(payload):
    """The bytes the platform signed (its apps/signing.py)."""
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def verify_signature(payload, signature_b64, public_key_b64):
    """True only for a payload the platform signed. Any doubt is a no."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not public_key_b64 or not signature_b64:
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        key.verify(base64.b64decode(signature_b64), canonical_json(payload))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


def naive_utc(iso_value):
    if not iso_value:
        return False
    value = datetime.fromisoformat(iso_value)
    if value.tzinfo:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value
