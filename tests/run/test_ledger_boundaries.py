# SPDX-License-Identifier: AGPL-3.0-only
"""Independent controls for admitted output, sealed evidence and observer ownership."""

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from jsonschema import Draft202012Validator
from pypdf import PdfWriter

from odfa11y import api
from odfa11y import publish as publication
from odfa11y.audit.export import Exporter
from odfa11y.errors import ToolFailure
from odfa11y.native.libreoffice import NativeConversion
from odfa11y.progress import ProgressEvent, Step, StepState
from tests.evidence.test_detached_review import rewrite_manifest
from tests.fixtures.native import native_fakes
from tests.fixtures.pdf import tagged_writer
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import read_schema
from tests.fixtures.writer import make_minimal_odt


def test_injected_export_cannot_select_an_unrelated_returned_pdf(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    unrelated = tmp_path / "unrelated.pdf"
    tagged_writer(["P"]).write(unrelated)
    original = unrelated.read_bytes()

    def misleading(*_args: object) -> Path:
        return unrelated

    native = replace(native_fakes(), export=cast(Exporter, misleading))
    destination = tmp_path / "output.pdf"
    with pytest.raises(ToolFailure, match="expected regular PDF"):
        api.export(source, destination, native_tools=native)
    assert not destination.exists()
    assert unrelated.read_bytes() == original


@pytest.mark.parametrize("kind", ["missing", "empty", "wrong", "truncated", "zero"])
def test_admission_checks_replacement_of_the_injected_exporter(tmp_path: Path, kind: str) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    destination = tmp_path / "existing.pdf"
    tagged_writer(["P"]).write(destination)
    original = destination.read_bytes()

    def inject(_source: Path, staged: Path, _settings) -> NativeConversion:
        if kind == "zero":
            PdfWriter().write(staged)
        elif kind != "missing":
            staged.write_bytes(
                {"empty": b"", "wrong": b"not pdf", "truncated": original[:-24]}[kind]
            )
        return NativeConversion("", "")

    native = replace(native_fakes(), export=inject)
    with pytest.raises(ToolFailure):
        api.export(source, destination, replace=True, native_tools=native)
    assert destination.read_bytes() == original
    assert (
        api.run(
            source, api.Plan.for_source(source), tmp_path / "run", native_tools=native
        ).failed_stage
        == api.Stage.EXPORT_SOURCE
    )
    compared = api.compare(source, source, native_tools=native)
    assert compared.report is None
    assert compared.failure is not None
    assert compared.failure.code == "tool-failed"


def test_typed_ledger_refuses_a_completed_stage_without_its_required_producer(
    tmp_path: Path,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    result = api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    assert result.passed
    path = bundle / "run.json"
    payload = json.loads(path.read_text())
    assert "human_review" not in payload
    assert "outcome_kind" not in payload
    (exported,) = [stage for stage in payload["stages"] if stage["name"] == "export-remediated"]
    exported["outcome"] = {
        "kind": "crashed",
        "failure": {
            "code": "tool-failed",
            "message": "Synthetic failure",
            "outcome_kind": "execution-failure",
            "details": "",
            "problems": [],
            "remedy": None,
        },
    }
    payload["artifacts"] = [
        item for item in payload["artifacts"] if item["role"] != "candidate-pdf"
    ]
    (bundle / "remediated.pdf").unlink()
    Draft202012Validator(read_schema("run")).validate(payload)
    path.write_text(json.dumps(payload))
    rewrite_manifest(bundle)
    verified = api.verify_evidence(bundle)
    assert verified.integrity == verified.run_format == "passed"
    assert verified.completeness == "failed"
    assert "prerequisite" in verified.problems[0]


def test_progress_observer_faults_do_not_hide_the_committed_run(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"

    def observer(event: ProgressEvent) -> None:
        if (event.step, event.state) in {
            (Step.PREPARE, StepState.RUNNING),
            (Step.PUBLISH_EVIDENCE, StepState.COMPLETED),
        }:
            message = "Unpublished local report path"
            raise OSError(message)

    result = api.run(
        source, api.Plan.for_source(source), bundle, profile=api.Profile.SOURCE, observer=observer
    )
    assert result.outcome_kind is api.OutcomeKind.PASSED
    assert [failure.event.step for failure in result.progress_failures] == [
        Step.PREPARE,
        Step.PUBLISH_EVIDENCE,
    ]
    assert api.verify_evidence(bundle).completeness == "passed"
    assert "Unpublished local report path" not in (bundle / "run.json").read_text()


def test_interruption_after_primary_commit_reports_sealed_evidence(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"

    def observer(event: ProgressEvent) -> None:
        if (event.step, event.state) == (Step.PUBLISH_EVIDENCE, StepState.COMPLETED):
            raise KeyboardInterrupt

    with pytest.raises(api.SealedRunInterruption) as stopped:
        api.run(
            source,
            api.Plan.for_source(source),
            bundle,
            profile=api.Profile.SOURCE,
            observer=observer,
        )
    assert stopped.value.outcome.evidence_directory == str(bundle)
    assert stopped.value.outcome.evidence_outcome is api.OutcomeKind.PASSED
    assert api.verify_evidence(bundle).completeness == "passed"


def test_interruption_during_post_rename_sync_recognizes_primary_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    original = publication._sync_directory

    def interrupt(directory: Path) -> None:
        if directory == tmp_path and (bundle / "manifest.json").is_file():
            raise KeyboardInterrupt
        original(directory)

    monkeypatch.setattr(publication, "_sync_directory", interrupt)
    with pytest.raises(api.SealedRunInterruption) as stopped:
        api.run(source, api.Plan.for_source(source), bundle, profile=api.Profile.SOURCE)
    assert stopped.value.outcome.evidence_directory == str(bundle)
    assert api.verify_evidence(bundle).completeness == "passed"


@pytest.mark.parametrize("interrupt", [False, True])
def test_batch_observation_at_commit_preserves_the_item_receipt(
    tmp_path: Path,
    interrupt: bool,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    (tmp_path / "reviewed.toml").write_text(plan_header(source))
    manifest = tmp_path / "batch.toml"
    manifest.write_text(
        'schema_version = 2\ncontract = "serial-journal-1"\n[[documents]]\n'
        'id = "item"\nsource = "source.odt"\nplan = "reviewed.toml"\n'
    )
    target = tmp_path / "batch"

    def observe(event: ProgressEvent) -> None:
        if (event.step, event.state) == (Step.PUBLISH_EVIDENCE, StepState.COMPLETED):
            if interrupt:
                raise KeyboardInterrupt
            message = "Progress delivery failed."
            raise OSError(message)

    if interrupt:
        stopped = api.batch(manifest, target, profile=api.Profile.SOURCE, observer=observe)
        assert stopped.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
        assert stopped.remaining_ids == ("item",)
        bundle = target / ".journal" / "item.work" / "bundle"
    else:
        batch = api.batch(manifest, target, profile=api.Profile.SOURCE, observer=observe)
        assert batch.outcome_kind is api.OutcomeKind.PASSED
        assert [item.event.item for item in batch.progress_failures] == ["item"]
        bundle = target / "item"
    assert api.verify_evidence(bundle).completeness == "passed"
    original = (bundle / "manifest.json").read_bytes()
    resumed = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert resumed.outcome_kind is api.OutcomeKind.PASSED
    assert (target / "item" / "manifest.json").read_bytes() == original
