# SPDX-License-Identifier: AGPL-3.0-only
"""Read-only contract checks for remote release and branch policy."""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, cast

from tools.github_api import query_json

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("name", "target", "enforcement", "conditions", "rules", "bypass_actors")


def compare_ruleset(expected: dict, observed: dict, *, public_fields: bool = False) -> list[str]:
    fields = FIELDS
    if public_fields and "bypass_actors" not in observed:
        fields = tuple(field for field in FIELDS if field != "bypass_actors")
    return [name for name in fields if expected.get(name) != observed.get(name)]


def _read(repository: str, suffix: str) -> Any:
    return cast("Any", query_json(repository, suffix))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default="resoltico/ODFA11y")
    parser.add_argument(
        "--public-fields",
        action="store_true",
        help="Permit GitHub to omit bypass actors from the ruleset response.",
    )
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", args.repository):
        parser.error("Choose an OWNER/REPO slug.")
    expected = json.loads((ROOT / ".github/rulesets/default-branch.json").read_text())
    rulesets = _read(args.repository, "rulesets")
    matches = [item["id"] for item in rulesets if item["name"] == expected["name"]]
    if len(matches) != 1:
        sys.stderr.write("Expected exactly one default branch ruleset.\n")
        return 2
    observed = _read(args.repository, f"rulesets/{matches[0]}")
    differ = compare_ruleset(expected, observed, public_fields=args.public_fields)
    release = _read(args.repository, "releases/latest")
    branch = _read(args.repository, "")
    if differ or not release["immutable"] or branch["default_branch"] != "main":
        sys.stdout.write(
            json.dumps({
                "ruleset_drift": differ,
                "release_immutable": release["immutable"],
                "default_branch": branch["default_branch"],
            })
            + "\n"
        )
        return 2
    sys.stdout.write(
        json.dumps({
            "ruleset": expected["name"],
            "immutable_release": release["tag_name"],
            "bypass_actors_checked": "bypass_actors" in observed,
        })
        + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
