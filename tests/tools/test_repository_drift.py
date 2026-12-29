# SPDX-License-Identifier: AGPL-3.0-only
"""The read-only policy comparison detects branch-creation enforcement drift."""

import json
import subprocess
import sys
from copy import deepcopy

from tests.fixtures.paths import REPOSITORY
from tools.check_repository_drift import compare_ruleset


def test_branch_creation_enforcement_is_part_of_ruleset_drift() -> None:
    path = REPOSITORY / ".github/rulesets/default-branch.json"
    declared = json.loads(path.read_text(encoding="utf-8"))
    observed = deepcopy(declared)
    assert compare_ruleset(declared, observed) == []
    gate = next(rule for rule in observed["rules"] if rule["type"] == "required_status_checks")
    gate["parameters"]["do_not_enforce_on_create"] = True
    assert compare_ruleset(declared, observed) == ["rules"]


def test_read_only_ruleset_checks_distinguish_hidden_bypass_policy_from_drift() -> None:
    path = REPOSITORY / ".github/rulesets/default-branch.json"
    declared = json.loads(path.read_text(encoding="utf-8"))
    observed = deepcopy(declared)
    del observed["bypass_actors"]
    assert compare_ruleset(declared, observed) == ["bypass_actors"]
    assert compare_ruleset(declared, observed, public_fields=True) == []
    observed["enforcement"] = "disabled"
    assert compare_ruleset(declared, observed, public_fields=True) == ["enforcement"]


def test_scheduled_policy_checker_can_start_without_installed_packages() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import sys; sys.path.insert(0, '.'); from tools.check_repository_drift import main; "
            "sys.argv.append('--help'); raise SystemExit(main())",
        ],
        cwd=REPOSITORY,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--public-fields" in result.stdout
