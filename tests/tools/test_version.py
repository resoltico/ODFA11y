# SPDX-License-Identifier: AGPL-3.0-only
"""Check project, installed metadata and runtime version reporting agree."""

import importlib.metadata
import json
import tomllib

import pytest
from jsonschema import Draft202012Validator, ValidationError

from odfa11y import __version__
from odfa11y.cli import main
from tests.fixtures.paths import REPOSITORY
from tests.fixtures.schema import read_schema


def test_project_version_is_installed_and_reported_by_runtime() -> None:
    root = REPOSITORY
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    assert "version" not in project.get("dynamic", [])
    assert project["version"] == importlib.metadata.version(project["name"]) == __version__


def test_cli_reports_installed_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"odfa11y {__version__} (odfa11y-cli/4)"


def test_discovery_validates_without_pinning_negotiated_capabilities(capsys) -> None:
    assert main(["--json", "--version"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    discovered = json.loads(captured.out)
    assert discovered["schema_version"] == 1
    assert discovered["cli_contract"] == "odfa11y-cli/4"
    assert discovered["capabilities"]["audit"] == "audit-result/3"
    validator = Draft202012Validator(read_schema("cli-version"))
    validator.validate(discovered)
    validator.validate({
        **discovered,
        "cli_contract": "odfa11y-cli/999",
        "capabilities": {"new-feature": "new-result/7"},
    })
    for invalid in (
        {**discovered, "schema_version": 3},
        {**discovered, "capabilities": {"audit": "audit-result/3\n"}},
        {**discovered, "capabilities": {"audit": {"version": 3}}},
        {**discovered, "capabilities": {"audit bad": "audit-result/3"}},
    ):
        with pytest.raises(ValidationError):
            validator.validate(invalid)
    with pytest.raises(ValidationError):
        Draft202012Validator(read_schema("cli")).validate(discovered)
