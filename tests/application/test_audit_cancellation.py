# SPDX-License-Identifier: AGPL-3.0-only
"""Standalone audit retains observed inputs across cooperative cancellation."""

from dataclasses import replace
from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.budget import Cancelled
from tests.fixtures.native import native_fakes
from tests.fixtures.pdf import text_pdf
from tests.fixtures.schema import assert_record_schema
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize("measured", [0, 1, 2])
def test_cancelled_audit_retains_only_the_measured_prefix(tmp_path: Path, measured: int) -> None:
    sources = [make_minimal_odt(tmp_path / f"{index}.odt") for index in range(3)]
    before = [path.read_bytes() for path in sources]
    output = tmp_path / "retained.sarif"
    output.write_bytes(b"earlier report")
    starts = 0

    def observe(event: api.ProgressEvent) -> None:
        nonlocal starts
        if event.step is api.Step.AUDIT_DOCUMENT and event.state is api.StepState.RUNNING:
            starts += 1

    def checkpoint() -> None:
        if starts > measured:
            raise Cancelled

    result = api.audit(
        sources,
        observer=observe,
        checkpoint=checkpoint,
        sarif=api.SarifRequest(tmp_path, api.FileTarget(output, replace=True)),
    )
    assert starts == measured + 1
    assert [item.source for item in result.inputs] == sources[:measured]
    assert [report.subject for report in result.reports] == list(map(str, sources[:measured]))
    assert result.unmeasured_inputs == tuple(map(str, sources[measured:]))
    assert result.failures == ()
    assert result.outcome_kind == "execution-failure"
    assert result.interruption is not None
    assert result.interruption.code == "operation-interrupted"
    assert result.representation is not None
    assert result.representation.commit_observation == "unpublished"
    assert result.representation.output is None
    assert result.representation.payload is None
    assert output.read_bytes() == b"earlier report"
    assert [path.read_bytes() for path in sources] == before
    assert_record_schema(result)


def test_validator_cancellation_retains_builtin_pdf_inspection(tmp_path: Path) -> None:
    first = make_minimal_odt(tmp_path / "source.odt")
    pdf = text_pdf(tmp_path / "candidate.pdf", [["Invented sample"]])
    last = tmp_path / "unmeasured.odt"
    calls = []

    def interrupted(*args, **kwargs):
        calls.append((args, kwargs))
        raise Cancelled

    result = api.audit(
        [first, pdf, last],
        schema=True,
        pdf_target=api.PdfTarget.UA1,
        sarif=api.SarifRequest(tmp_path),
        native_tools=replace(native_fakes(), validate=interrupted),
    )
    assert len(calls) == 1
    assert result.unmeasured_inputs == (str(last),)
    assert [item.source for item in result.inputs] == [first, pdf]
    assert [report.kind for report in result.reports] == ["odf", "pdf"]
    assert [(check.check, check.state) for check in result.inputs[1].observations] == [
        ("odf-schema", "inapplicable"),
        ("pdf-validation", "unmeasured"),
    ]
    assert result.failures == ()
    assert result.interruption is not None
    assert result.interruption.code == "operation-interrupted"
    assert result.representation is not None
    assert result.representation.payload is None


def test_stop_after_last_inspection_still_does_not_publish_sarif(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    output = tmp_path / "report.sarif"
    completed = False

    def observe(event: api.ProgressEvent) -> None:
        nonlocal completed
        if event.step is api.Step.AUDIT_DOCUMENT and event.state is api.StepState.COMPLETED:
            completed = True

    def checkpoint() -> None:
        if completed:
            raise Cancelled

    result = api.audit(
        source,
        observer=observe,
        checkpoint=checkpoint,
        sarif=api.SarifRequest(tmp_path, api.FileTarget(output)),
    )
    assert len(result.reports) == 1
    assert result.unmeasured_inputs == ()
    assert result.interruption is None
    assert result.inspection_outcome == "passed"
    assert result.representation is not None
    assert result.representation.failure is not None
    assert result.representation.failure.code == "operation-interrupted"
    assert result.representation.commit_observation == "unpublished"
    assert not output.exists()
