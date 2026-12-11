# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the stub platform's catalog (the contract in docs/plans/self-hosted.md).

python3 catalog.py <out file> <series> <free app: key,module,name,repo> \
    <free app sha> <mail pro sha> <ai pro sha or "">

An empty sha leaves the app out of the series (no commit for it).
"""

import json
import os
import sys

out, series, free, free_sha, mail_sha, ai_sha = sys.argv[1:7]
free_key, free_module, free_name, free_repo = free.split(",")

HERE = os.path.dirname(os.path.abspath(__file__))


def lock(key):
    """The platform's hashed lock of an app's Python packages per series
    (copied from odoo-mcp-pro-admin's apps/python_locks/<key>-<series>.txt):
    {series: [lines]}, comments left out."""
    path = os.path.join(HERE, f"{key}-{series}.txt")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as handle:
        lines = [line.strip() for line in handle]
    return {series: [line for line in lines if line and not line.startswith("#")]}


def app(key, module, name, repo, sha, paid, python=None):
    return {
        "key": key,
        "module": module,
        "name": name,
        "summary": f"{name}, served by the e2e stub platform",
        "paid": paid,
        "source": {
            "repo": repo,
            "commits": {series: sha} if sha else {},
            "requires": [],
            "python": python or {},
            "python_lock": True,
        },
    }


catalog = {
    "apps": [
        app(free_key, free_module, free_name, free_repo, free_sha, False),
        app(
            "mail_pro",
            "pan_mail_pro",
            "Mail Pro",
            "https://github.com/pantalytics/pan_mail_pro",
            mail_sha,
            True,
        ),
        app(
            "ai_pro",
            "pan_ai_pro",
            "AI Pro",
            "https://github.com/pantalytics/pan_ai_pro",
            ai_sha,
            True,
            lock("ai_pro"),
        ),
    ]
}
with open(out, "w", encoding="utf-8") as handle:
    json.dump(catalog, handle, indent=2)
