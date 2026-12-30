# SPDX-License-Identifier: AGPL-3.0-only
"""Acceptance controls for the independently reported plan and CLI defects."""

from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.cli import main
from tests.fixtures.documents import Variant, make_flat
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import assert_cli_schema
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
    text = api.format_plan(before).representation.payload
    assert text is not None
    assert text == api.format_plan(after).representation.payload
    assert api.diff_plans(before, after).answer_diff == ""
    before.write_bytes(text)
    assert api.format_plan(before).representation.payload == text


def test_regeneration_advice_names_the_available_command(tmp_path: Path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    plan = tmp_path / "reviewed.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    source.write_bytes(source.read_bytes() + b"\n")
    assert main(["plan", "check", str(source), str(plan)]) == 4
    err = capsys.readouterr().err
    assert "Create a newly bound plan and review answers that no longer match." in err
    assert "--from" not in err
    assert main(["plan", "create", str(source), "--output", "-"]) == 0
    assert "schema_version = 2" in capsys.readouterr().out


def test_selected_mode_survives_parser_error(capsys) -> None:
    assert main(["--json", "audit", "--width", "BAD", "source.odt"]) == 4
    response = capsys.readouterr()
    payload = assert_cli_schema(response.out)
    assert payload["kind"] == "invocation-error"
    assert payload["outcome_kind"] == "usage-error"
    assert not response.err

    assert main(["audit", "--sarif", "-", "--width", "BAD", "source.odt"]) == 4
    response = capsys.readouterr()
    assert not response.out
    assert "usage:" in response.err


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
