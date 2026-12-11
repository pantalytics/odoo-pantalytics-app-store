# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the stub platform's catalog (the contract in docs/plans/self-hosted.md).

python3 catalog.py <out file> <series> <open style sha> <mail pro sha>
"""

import json
import sys

out, series, style_sha, mail_sha = sys.argv[1:5]


def app(key, module, name, repo, sha, paid):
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
            "python": [],
        },
    }


catalog = {
    "apps": [
        app(
            "style_pro",
            "pan_style_pro",
            "Open Style",
            "https://github.com/pantalytics/odoo-style-pro",
            style_sha,
            False,
        ),
        app(
            "mail_pro",
            "pan_mail_pro",
            "Mail Pro",
            "https://github.com/pantalytics/pan_mail_pro",
            mail_sha,
            True,
        ),
    ]
}
with open(out, "w", encoding="utf-8") as handle:
    json.dump(catalog, handle, indent=2)
