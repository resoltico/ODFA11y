# SPDX-License-Identifier: AGPL-3.0-only
"""Secondary file and directory errors cannot erase committed application results."""

import errno
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from odfa11y import api, publish
from odfa11y.application import report_output
from odfa11y.errors import IoFailure
from odfa11y.evidence import check_bundle
from odfa11y.publish import PublicationSyncFailure
from tests.fixtures.native import native_fakes
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt


def test_run_distinguishes_staged_file_and_sealed_directory_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    plan = api.Plan.for_source(source)
    target = tmp_path / "bundle"

    def deny(path: Path) -> None:
        if path.name.startswith(".odfa11y-output-"):
            raise OSError(errno.EIO, "Staging I/O fault.")

    with monkeypatch.context() as patch:
        patch.setattr(publish, "_sync_directory", deny)
        with pytest.raises(IoFailure, match="finish staging"):
            api.run(source, plan, target, profile=api.Profile.SOURCE)
    assert not target.exists()

    def fail_after_commit(path: Path) -> None:
        if path == tmp_path and target.is_dir():
            raise OSError(errno.EIO, f"Publication I/O fault at {target}.")

    monkeypatch.setattr(publish, "_sync_directory", fail_after_commit)
    with pytest.raises(api.SealedRunSyncFailure) as error:
        api.run(source, plan, target, profile=api.Profile.SOURCE)
    assert error.value.outcome.output_phase == "evidence-sync"
    assert error.value.outcome.evidence_directory == str(target)
    assert str(target) not in error.value.outcome.failure.message
    assert error.value.outcome.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert check_bundle(target) == []
    assert source.read_bytes() == original


@pytest.mark.parametrize("operation", ["export", "remediate"])
def test_standalone_file_commit_retains_observed_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    target = tmp_path / ("result.pdf" if operation == "export" else "result.odt")

    def fail_after_commit(path: Path) -> None:
        if path == tmp_path and target.is_file():
            raise OSError(errno.EIO, "Publication I/O fault.")

    monkeypatch.setattr(publish, "_sync_directory", fail_after_commit)
    if operation == "export":
        result = api.export(source, target, native_tools=native_fakes())
        failure = result.failure
        assert result.output == target
        assert target.read_bytes().startswith(b"%PDF")
    else:
        plan = tmp_path / "plan.toml"
        plan.write_text(
            plan_header(source) + '[decisions."document.metadata"]\ntitle = "Invented"\n',
            encoding="utf-8",
        )
        result = api.publish_remediation(source, plan, output=api.FileTarget(target))
        failure = result.output_failure
        assert result.destination == target
        assert result.published
        assert target.read_bytes() != original
    assert failure is not None
    assert failure.code == PublicationSyncFailure.code
    assert result.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert source.read_bytes() == original


@pytest.mark.parametrize(
    ("private_requested", "stop_after_private", "expected"),
    [(False, False, "not-requested"), (True, False, "unpublished"), (True, True, "committed")],
)
def test_run_stop_preserves_private_output_intent_and_commit(
    tmp_path: Path, private_requested: bool, stop_after_private: bool, expected: str
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    target = tmp_path / "bundle"
    private = tmp_path / "private.xml" if private_requested else None
    request = api.CancelRequest()
    at_commit = private if stop_after_private else target / "manifest.json"

    def checkpoint() -> None:
        assert at_commit is not None
        if at_commit.exists():
            request.request()
        request.check()

    if not private_requested:

        def stop_after_evidence(event: api.ProgressEvent) -> None:
            if (event.step, event.state) == (api.Step.PUBLISH_EVIDENCE, api.StepState.COMPLETED):
                checkpoint()

        observer = stop_after_evidence
    else:
        observer = None

    with pytest.raises(api.SealedRunInterruption) as stopped:
        api.run(
            source,
            api.Plan.for_source(source),
            target,
            profile=api.Profile.PRODUCTION,
            native_tools=native_fakes(),
            private_validator_report=private,
            checkpoint=checkpoint,
            observer=observer,
        )
    assert stopped.value.requested_private_commit == expected
    assert private is None or private.is_file() == stop_after_private
    assert api.verify_evidence(target).completeness == "passed"


def test_private_sync_failure_redacts_the_detached_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    target = tmp_path / "bundle"
    private = tmp_path / "private.xml"

    def fail_after_private_commit(parent: Path) -> None:
        if parent == tmp_path and private.is_file():
            raise OSError(errno.EIO, f"Private XML publication fault at {private}.")

    monkeypatch.setattr(publish, "_sync_directory", fail_after_private_commit)
    with pytest.raises(api.PrivateValidatorReportError) as stopped:
        api.run(
            source,
            api.Plan.for_source(source),
            target,
            profile=api.Profile.PRODUCTION,
            native_tools=native_fakes(),
            private_validator_report=private,
        )
    assert private.is_file()
    assert check_bundle(target) == []
    assert stopped.value.outcome.output_phase == "private-after-commit"
    assert str(private) not in stopped.value.outcome.failure.message


def test_named_plan_preflights_destination_before_missing_source(tmp_path: Path) -> None:
    missing = tmp_path / "missing.odt"
    output = tmp_path / "plan.toml"
    output.write_bytes(b"keep")
    with pytest.raises(api.OutputOccupied) as occupied:
        api.plan(missing, output=api.FileTarget(output))
    assert occupied.value.remedy == api.Remedy(api.RemedyAction.REPLACE_REGULAR_FILE, output.name)
    assert output.read_bytes() == b"keep"
    absent = tmp_path / "absent.toml"
    refused = api.plan(missing, output=api.FileTarget(absent))
    assert refused.outcome_kind is api.OutcomeKind.ERRORS
    assert refused.representation is None
    assert refused.report.findings[0].rule_id == "PKG001"
    assert not absent.exists()


def test_named_sarif_distinguishes_inspection_representation_and_delivery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    target = tmp_path / "result.sarif"

    def exit_number(outcome):
        return {api.OutcomeKind.PASSED: 0, api.OutcomeKind.EXECUTION_FAILURE: 3}[outcome]

    request = api.SarifRequest(tmp_path, api.FileTarget(target), exit_number)

    def format_failure(*_args, **_kwargs):
        message = "Cannot format the private report."
        raise IoFailure(message)

    with monkeypatch.context() as patch:
        patch.setattr(report_output, "sarif_log", format_failure)
        result = api.audit(source, sarif=request)
    assert result.inspection_outcome is api.OutcomeKind.PASSED
    assert result.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert result.representation is not None
    assert result.representation.failure is not None
    assert result.representation.output is not None
    assert result.representation.output.published
    sarif = json.loads(target.read_bytes())["runs"][0]
    assert sarif["results"] == []
    assert sarif["invocations"][0]["exitCode"] == 3
    assert sarif["invocations"][0]["executionSuccessful"] is False
    target.unlink()

    def before_commit(_stage, _destination, *, replace):
        raise OSError(errno.EIO, "Cannot commit output.")

    with monkeypatch.context() as patch:
        patch.setattr(publish, "_commit_file", before_commit)
        stopped = api.audit(source, sarif=request)
    assert stopped.inspection_outcome is api.OutcomeKind.PASSED
    assert stopped.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert stopped.representation is not None
    assert stopped.representation.failure is None
    assert stopped.representation.output is not None
    assert stopped.representation.output.state == "failed"
    assert not target.exists()

    def after_commit(path: Path) -> None:
        if path == tmp_path:
            raise OSError(errno.EIO, "Cannot sync published output.")

    monkeypatch.setattr(publish, "_sync_directory", after_commit)
    committed = api.audit(source, sarif=request)
    assert committed.inspection_outcome is api.OutcomeKind.PASSED
    assert committed.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert committed.representation is not None
    assert committed.representation.output is not None
    assert committed.representation.output.state == "durability-unconfirmed"
    invocation = json.loads(target.read_bytes())["runs"][0]["invocations"][0]
    assert invocation == {"exitCode": 0, "executionSuccessful": True}


def test_named_report_rechecks_source_alias_after_inspection(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    target = tmp_path / "result.sarif"

    def introduce_alias(event):
        if event.step == api.Step.AUDIT_DOCUMENT and event.state == api.StepState.COMPLETED:
            target.hardlink_to(source)

    result = api.audit(
        source,
        sarif=api.SarifRequest(tmp_path, api.FileTarget(target, replace=True)),
        observer=introduce_alias,
    )
    assert result.inspection_outcome is api.OutcomeKind.PASSED
    assert result.outcome_kind is api.OutcomeKind.USAGE_ERROR
    assert result.representation is not None
    assert result.representation.output is not None
    assert result.representation.output.failure is not None
    remedy = result.representation.output.failure.remedy
    assert remedy is not None
    assert remedy.action == api.RemedyAction.CHOOSE_DISTINCT_FILE
    assert target.samefile(source)
    assert source.read_bytes() == original


def test_application_cleanup_fault_retains_sealed_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    target = tmp_path / "bundle"
    real = tempfile.TemporaryDirectory

    @contextmanager
    def fail_cleanup(*args, **kwargs):
        with real(*args, **kwargs) as temporary:
            yield temporary
        if kwargs.get("prefix") == "odfa11y-run-":
            raise OSError(errno.EIO, f"Private scratch path {temporary}.")

    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "TemporaryDirectory", fail_cleanup)
        with pytest.raises(api.SealedRunCleanupFailure) as committed:
            api.run(source, api.Plan.for_source(source), target, profile=api.Profile.SOURCE)
    outcome = committed.value.outcome
    assert outcome.evidence_status == "sealed"
    assert outcome.evidence_outcome == "passed"
    assert outcome.output_phase == "evidence-cleanup"
    assert outcome.outcome_kind == "execution-failure"
    assert outcome.failure.code == "evidence-cleanup-failed"
    assert "odfa11y-run-" not in outcome.failure.message
    assert api.verify_evidence(target).completeness == "passed"
    assert source.read_bytes() == original
