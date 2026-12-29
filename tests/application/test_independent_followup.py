# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance controls for the independently reported plan and CLI defects."""

import json
from pathlib import Path

import pytest

import odfa11y as api
from odfa11y.cli import main
from tests.fixtures.documents import Variant, make_flat
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import assert_record_schema
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize("value", ['profile = "bogus"', 'timeout = "bad"', "evidence_bytes = 2.0"])
def test_invalid_config_cannot_be_masked_by_valid_flags(tmp_path: Path, value: str) -> None:
    config = tmp_path / "workflow.toml"
    config.write_text("[workflow]\n" + value, encoding="utf-8")
    with pytest.raises(api.InvalidOption):
        api.workflow_settings(
            config=config, flags={"profile": "source", "timeout": 12, "evidence_bytes": 100}
        )


def test_reordered_plan_tables_format_to_one_replayable_representation(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    metadata = '[decisions."document.metadata"]\ntitle = "Reviewed title"\n'
    addresses = '[decisions."text.linkify_addresses"]\nenabled = true\n'
    before = tmp_path / "before.toml"
    after = tmp_path / "after.toml"
    before.write_text(plan_header(source) + metadata + addresses, encoding="utf-8")
    after.write_text(plan_header(source) + addresses + metadata, encoding="utf-8")
    text = api.format_plan(before)
    assert text == api.format_plan(after)
    assert api.diff_plans(before, after).answer_diff == ""
    before.write_text(text, encoding="utf-8")
    assert api.format_plan(before) == text


def test_regeneration_advice_names_the_available_command(tmp_path: Path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    plan = tmp_path / "reviewed.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    source.write_bytes(source.read_bytes() + b"\n")
    assert main(["plan", "check", str(source), str(plan)]) == 4
    err = capsys.readouterr().err
    assert "odfa11y plan create SOURCE" in err
    assert "--from" not in err
    assert main(["plan", "create", str(source)]) == 0
    assert "schema_version = 2" in capsys.readouterr().out


@pytest.mark.parametrize("mode", ["json", "sarif"])
def test_selected_mode_survives_parser_error(mode: str, capsys) -> None:
    assert main(["audit", f"--format={mode}", "--width", "BAD", "source.odt"]) == 4
    payload = json.loads(capsys.readouterr().out)
    if mode == "json":
        assert payload["kind"] == "invocation-failure"
        assert payload["error"]["outcome_kind"] == "usage-error"
        assert_record_schema(api.invocation_failure(api.InvalidOption("Bad width.")))
    else:
        (invocation,) = payload["runs"][0]["invocations"]
        assert invocation["executionSuccessful"] is False
        assert invocation["exitCode"] == 4


def test_contrast_failure_has_artifact_bound_review_questions(tmp_path: Path) -> None:
    body = '<office:text><text:p text:style-name="Pale">Faint text</text:p></office:text>'
    styles = (
        '<style:style style:name="Pale" style:family="paragraph">'
        '<style:text-properties fo:color="#EEEEEE" fo:background-color="#FFFFFF" '
        'fo:font-size="12pt" fo:font-weight="normal"/></style:style>'
    )
    source = make_flat(tmp_path, "text", Variant(body=body, automatic_styles=styles))
    output = tmp_path / "out"
    result = api.run(source, api.Plan.for_source(source), output, profile=api.Profile.SOURCE)
    questions = {item.id: item.text for item in result.human_review}
    for artifact in ("source", "candidate"):
        assert "minimum 4.5" in questions[f"{artifact}.contrast.1"]
    source_report = result.stages[0].report
    assert source_report is not None
    assert any(f.rule_id == "CONTRAST001" for f in source_report.findings)
