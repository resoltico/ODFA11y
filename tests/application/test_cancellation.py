# SPDX-License-Identifier: AGPL-3.0-only
"""Cooperative operation stops preserve file visibility independently."""

from pathlib import Path

from odfa11y import api
from odfa11y.budget import Cancelled
from tests.fixtures.native import native_fakes, refusing
from tests.fixtures.pdf import text_pdf
from tests.fixtures.writer import make_minimal_odt


def test_audit_cancellation_inside_source_copy_does_not_launch_tools(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    calls = []
    observed = 0
    started = False

    def begin(event: api.ProgressEvent) -> None:
        nonlocal started
        if event.step is api.Step.AUDIT_DOCUMENT and event.state is api.StepState.RUNNING:
            started = True

    def stop_after_chunk() -> None:
        nonlocal observed
        if started:
            observed += 1
            if observed == 2:
                raise Cancelled

    operations = api.NativeTools(validator=refusing(calls))
    result = api.audit(
        source,
        native_tools=operations,
        pdf_target=api.PdfTarget.UA1,
        checkpoint=stop_after_chunk,
        observer=begin,
    )
    assert result.outcome_kind == "execution-failure"
    assert result.interruption is not None
    assert result.interruption.code == "operation-interrupted"
    assert result.inputs == ()
    assert result.unmeasured_inputs == (str(source),)
    assert calls == []
    assert source.read_bytes() == original


def test_plan_checkpoint_during_private_staging_refuses_replacement(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_bytes(b"keep existing plan")

    def stop_when_staged() -> None:
        if next(tmp_path.glob(".odfa11y-output-*.tmp"), None) is not None:
            raise Cancelled

    result = api.plan(
        source, output=api.FileTarget(plan, replace=True), checkpoint=stop_when_staged
    )
    representation = result.representation
    assert representation is not None
    receipt = representation.output
    assert receipt is not None
    assert receipt.commit_observation == "unpublished"
    assert receipt.failure is not None
    assert receipt.failure.code == "operation-interrupted"
    assert plan.read_bytes() == b"keep existing plan"
    assert not list(tmp_path.glob(".odfa11y-output-*.tmp"))


def test_compare_stops_before_sarif_after_committing_differences(tmp_path: Path) -> None:
    lines = ["A Writer layout control", "The same text", "An unchanged sequence"]
    source = text_pdf(tmp_path / "source.pdf", [lines], top=180)
    candidate = text_pdf(tmp_path / "candidate.pdf", [lines], top=140)
    differences = tmp_path / "images"
    sarif = tmp_path / "findings.sarif"

    def stop_after_differences() -> None:
        if differences.exists():
            raise Cancelled

    result = api.compare(
        source,
        candidate,
        diff_dir=differences,
        sarif=api.SarifRequest(tmp_path, api.FileTarget(sarif)),
        checkpoint=stop_after_differences,
    )
    assert result.outcome_kind == "execution-failure"
    assert result.publications == {"differences": "committed", "sarif": "unpublished"}
    assert result.representation is not None
    assert result.representation.failure is not None
    assert result.representation.failure.code == "operation-interrupted"
    assert not sarif.exists()
    assert (differences / "page-001-diff.png").read_bytes().startswith(b"\x89PNG")


def test_export_does_not_poll_between_commit_and_returned_fact(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    pdf = tmp_path / "output.pdf"

    def check_after_commit() -> None:
        if pdf.exists():
            raise Cancelled

    result = api.export(source, pdf, native_tools=native_fakes(), checkpoint=check_after_commit)
    assert result.outcome_kind == "passed"
    assert result.output == pdf
    assert pdf.read_bytes().startswith(b"%PDF")
