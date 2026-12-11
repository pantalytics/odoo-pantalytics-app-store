# SPDX-License-Identifier: AGPL-3.0-or-later
"""Write the stub platform's catalog (the contract in docs/plans/self-hosted.md).

python3 catalog.py <out file> <series> <free app: key,module,name,repo> \
    <free app sha> <mail pro sha> <ai pro sha or "">

An empty sha leaves the app out of the series (no commit for it).
"""

import json
import sys

out, series, free, free_sha, mail_sha, ai_sha = sys.argv[1:7]
free_key, free_module, free_name, free_repo = free.split(",")

# What AI Pro's CI tests with: the platform's pins for it.
AI_PRO_PYTHON = [
    "pydantic-ai-slim[openai,mcp]==2.31.1",
    "markdown2==2.5.4",
    "cryptography==51.0.1",
    "pyOpenSSL==26.5.1",
]


def app(key, module, name, repo, sha, paid, python=()):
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
            "python": list(python),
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
            AI_PRO_PYTHON,
        ),
    ]
}
with open(out, "w", encoding="utf-8") as handle:
    json.dump(catalog, handle, indent=2)
