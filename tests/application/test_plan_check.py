# SPDX-License-Identifier: AGPL-3.0-only
"""Compiled review inputs remain independent of guarded application."""

import hashlib
from pathlib import Path

import pytest

from odfa11y import api
from tests.fixtures.schema import assert_record_schema
from tests.fixtures.writer import make_minimal_odt


def test_named_plan_output_and_check_preserve_source(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    original = source.read_bytes()
    target = tmp_path / "reviewed.toml"
    result = api.plan(source, output=api.FileTarget(target))
    assert result.representation is not None
    assert result.representation.output is not None
    assert result.representation.output.published
    in_memory = api.plan(source).representation
    assert in_memory is not None
    assert target.read_bytes() == in_memory.payload
    initial = api.check_plan(source, target)
    assert initial.answered == 0
    assert initial.unanswered >= 1
    assert_record_schema(initial)
    assert in_memory.payload is not None
    marker = '[decisions."document.metadata"]'
    before, _, metadata = in_memory.payload.decode("utf-8").partition(marker)
    assert metadata
    target.write_text(
        before + marker + metadata.replace("unanswered = true", 'title = "Reviewed document"', 1),
        encoding="utf-8",
    )
    assert api.check_plan(source, target).answered == 1
    assert source.read_bytes() == original
    assert not (tmp_path / "reviewed.odt").exists()
    with pytest.raises(api.OutputOccupied):
        api.plan(source, output=api.FileTarget(target))
    assert api.check_plan(source, target).answered == 1
    with pytest.raises(api.OutputOccupied):
        api.plan(source, output=api.FileTarget(source))
    assert source.read_bytes() == original


def test_released_plan_grammar_is_visibly_refused(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    retired = tmp_path / "released.toml"
    retired.write_text(
        f'[plan]\nschema_version = 1\ngenerator = "0.9.0"\nsource.sha256 = "{digest}"\n'
        '[decisions."document.metadata"]\ntitle = "Reviewed in the previous format"\n',
        encoding="utf-8",
    )
    with pytest.raises(api.PlanError, match="Generate a fresh version 2"):
        api.check_plan(source, retired)


def test_current_unanswered_marker_and_answer_cannot_be_combined(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    target = tmp_path / "reviewed.toml"
    result = api.plan(source)
    assert result.template is not None
    target.write_text(result.template + '\ntitle = "Copied into unanswered block"\n')
    with pytest.raises(api.PlanError):
        api.check_plan(source, target)


def test_plan_format_and_diff_do_not_infer_or_carry_answers(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    initial = tmp_path / "initial.toml"
    api.plan(source, output=api.FileTarget(initial))
    parsed = api.load_plan(initial)
    canonical = tmp_path / "canonical.toml"
    formatted = api.format_plan(initial, output=api.FileTarget(canonical))
    assert formatted.representation.output is not None
    assert formatted.representation.output.published
    assert api.load_plan(canonical) == parsed
    assert api.diff_plans(initial, canonical).answer_diff == ""

    reviewed = tmp_path / "reviewed.toml"
    marker = '[decisions."document.metadata"]'
    before, _, metadata = canonical.read_text().partition(marker)
    reviewed.write_text(
        before + marker + metadata.replace("unanswered = true", 'title = "New title"', 1)
    )
    difference = api.diff_plans(initial, reviewed)
    assert_record_schema(difference)
    assert difference.before_sha256 == difference.after_sha256
    assert "New title" in difference.answer_diff
    assert not api.load_plan(initial).decisions


def test_declined_answer_remains_explicit_without_compiling_an_edit(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    target = tmp_path / "reviewed.toml"
    template = api.plan(source).template
    assert template is not None
    target.write_text(template.replace("unanswered = true", "declined = true", 1))
    result = api.check_plan(source, target)
    assert result.declined == 1
    assert result.answered == 0
    destination = tmp_path / "candidate.odt"
    guarded = api.preview_remediation(source, target)
    assert any(question.declined for question in guarded.unanswered)
    assert not destination.exists()
