# SPDX-License-Identifier: AGPL-3.0-only
"""The root use cases own continuation, effective policy and native tool selection."""

import importlib
import json
from dataclasses import replace
lazy from collections.abc import Iterator
lazy from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.errors import IoFailure, ToolFailure
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from tests.fixtures.native import native_fakes
from tests.fixtures.pdf import text_pdf
from tests.fixtures.schema import assert_record_schema
from tests.fixtures.writer import make_minimal_odt


def test_multi_input_audit_retains_success_after_execution_failure(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    missing = tmp_path / "missing.odt"
    result = api.audit([missing, source])
    assert len(result.inputs) == 2
    assert isinstance(result.inputs[0].error, IoFailure)
    assert result.inputs[1].error is None
    assert result.outcome_kind == api.OutcomeKind.EXECUTION_FAILURE
    assert len(result.reports) == 1
    serialized = assert_record_schema(result)
    assert serialized["outcome_kind"] == "execution-failure"
    inputs = serialized["inputs"]
    assert isinstance(inputs, list)
    first = inputs[0]
    assert isinstance(first, dict)
    assert "error" not in first
    rendered = json.dumps(result.as_dict())
    assert rendered is not None
    assert (
        next(
            item
            for item in json.loads(rendered)["inputs"][1]["reports"][0]["facts"]
            if item["producer"] == "odf-metadata"
        )["title"]
        == "Synthetic accessible document"
    )


def test_partial_input_reports_survive_later_failure_and_sarif_is_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = ToolFailure("Controlled validator failure")

    def inspect(source: Path, **_options: object) -> Iterator[api.Report]:
        report = api.Report(kind=ReportKind.PDF, subject=source.name, _sources=(source,))
        report.raise_(rules.PDF006)
        yield report
        raise failure

    monkeypatch.setattr(
        importlib.import_module("odfa11y.application.audit"), "audit_document", inspect
    )
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF")
    result = api.audit(source)
    assert len(result.reports) == 1
    assert result.failures[0].error is failure
    assert result.outcome_kind == api.OutcomeKind.EXECUTION_FAILURE
    assert json.dumps(result.as_dict()) is not None


def test_source_profile_is_a_value_and_needs_no_native_tool(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    prepared = api.plan(source)
    assert prepared.outcome_kind == api.OutcomeKind.PASSED
    assert prepared.template is not None
    plan_path = tmp_path / "review.plan.toml"
    plan_path.write_text(prepared.template)
    result = api.run(
        source,
        plan_path,
        tmp_path / "evidence",
        settings=api.workflow_settings(
            flags={"profile": "source"},
            environment={"ODFA11Y_TIMEOUT": "7"},
        ),
    )
    assert result.outcome_kind == api.OutcomeKind.PASSED
    assert result.profile is api.Profile.SOURCE
    assert result.toolchain.libreoffice is None
    assert api.verify_evidence(tmp_path / "evidence").outcome_kind == api.OutcomeKind.PASSED


def test_compare_and_integrity_results_own_their_status(tmp_path: Path) -> None:
    source = text_pdf(tmp_path / "source.pdf", [["Example"]])
    result = api.compare(source, source)
    assert result.outcome_kind == api.OutcomeKind.PASSED
    assert result.report is not None
    assert result.report.error_count == 0
    integrity = api.verify_evidence(tmp_path / "missing")
    assert integrity.outcome_kind == api.OutcomeKind.ERRORS
    assert integrity.problems


def test_doctor_retains_controlled_error_and_uses_shared_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = ToolFailure("Controlled environment failure")
    selected = api.Tools("office", "validator", 7)
    visited = []

    def unavailable(requested: str | Path | None) -> str:
        visited.append(requested)
        raise failure

    native = replace(native_fakes(), locate=unavailable)
    result = api.doctor(tools=selected, native_tools=native)
    assert visited == ["office"]
    assert result.error is failure
    assert result.outcome_kind == api.OutcomeKind.EXECUTION_FAILURE
    assert result.as_dict()["outcome_kind"] == "execution-failure"


def test_audit_refuses_an_empty_selection_before_inspection() -> None:
    with pytest.raises(api.InvalidOption, match="at least one source"):
        api.audit([])


@pytest.mark.parametrize("pdf_first", [False, True])
def test_requested_validator_is_lazy_and_failed_resolution_keeps_both_kinds(
    tmp_path: Path, pdf_first: bool
) -> None:
    odf = make_minimal_odt(tmp_path / "source.odt")
    first = text_pdf(tmp_path / "first.pdf", [["Example"]])
    second = text_pdf(tmp_path / "second.pdf", [["Example"]])
    calls = []

    def unavailable(requested):
        calls.append(requested)
        message = "Controlled validator discovery failure."
        raise api.ToolUnavailable(message)

    tools = api.Tools(verapdf="selected-validator")
    native = replace(native_fakes(), validator=unavailable)

    def inspect(sources):
        return api.audit(
            sources, tools=tools, schema=True, pdf_target=api.PdfTarget.UA1, native_tools=native
        )

    odf_only = inspect(odf)
    assert calls == []
    assert [(item.check, item.state) for item in odf_only.inputs[0].observations] == [
        ("odf-schema", "completed"),
        ("pdf-validation", "inapplicable"),
    ]

    order = [first, odf, second] if pdf_first else [odf, first, second]
    mixed = inspect(order)
    assert [item.source for item in mixed.inputs] == order
    assert calls == ["selected-validator"]
    items = {item.source: item for item in mixed.inputs}
    assert [report.kind for report in items[odf].reports] == ["odf"]
    assert items[odf].failure is None
    for pdf in (first, second):
        assert [report.kind for report in items[pdf].reports] == ["pdf"]
        assert [(item.check, item.state) for item in items[pdf].observations] == [
            ("odf-schema", "inapplicable"),
            ("pdf-validation", "failed"),
        ]
        failure = items[pdf].failure
        assert failure is not None
        assert failure.code == "tool-unavailable"
    assert mixed.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE


def test_audit_resolves_once_for_two_pdfs_and_keeps_corrupt_odf(
    tmp_path: Path,
) -> None:
    broken = tmp_path / "broken.odt"
    broken.write_bytes(b"PK not a valid package")
    first = text_pdf(tmp_path / "first.pdf", [["Example"]])
    second = text_pdf(tmp_path / "second.pdf", [["Example"]])
    calls = []

    def resolve(path):
        calls.append(path)
        return "veraPDF"

    native = replace(native_fakes(), validator=resolve)
    result = api.audit([broken, first, second], pdf_target=api.PdfTarget.UA1, native_tools=native)
    assert calls == [None]
    assert [item.reports[0].kind for item in result.inputs] == ["odf", "pdf", "pdf"]
    assert result.inputs[0].reports[0].findings[0].rule_id == "PKG001"
    for item in result.inputs[1:]:
        assert [report.kind for report in item.reports] == ["pdf", "pdf-validation"]
        assert item.observations[0].state == "completed"
