# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only JSON transport for GitHub repository checks."""

import json
import subprocess


def query_json(repository: str, endpoint: str, *, paginate: bool = False) -> object:
    """Read JSON from the GitHub repository API through gh."""
    args = ["gh", "api", f"repos/{repository}/{endpoint}".rstrip("/")]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    response = subprocess.run(args, check=True, capture_output=True, timeout=120)  # noqa: S603  Arguments select a local tool without a shell.
    return json.loads(response.stdout)
