# SPDX-License-Identifier: AGPL-3.0-only
"""Durable summary replacement requires the matching journal identity."""

import errno
import importlib
import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from odfa11y import api, publish
from odfa11y.cli import main
from tests.batch.test_batch_reconciliation import _arguments, _durable_files, _inputs
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import read_schema
from tests.fixtures.writer import make_minimal_odt

_runner = importlib.import_module("odfa11y.batch.execute")
_summary = importlib.import_module("odfa11y.batch.summary")


def _batch(root: Path, folder: str, *, missing_title: bool = False) -> tuple[Path, Path]:
    directory = root / folder
    directory.mkdir()
    manifest = _inputs(directory, "item")
    if missing_title:
        source = make_minimal_odt(directory / "doc.odt", title="")
        (directory / "plan.toml").write_text(plan_header(source))
    output = directory / "output"
    status = api.batch(manifest, output, profile=api.Profile.SOURCE).outcome_kind
    assert status is (api.OutcomeKind.ERRORS if missing_title else api.OutcomeKind.PASSED)
    return manifest, output


def test_public_summary_agrees_with_published_checkpoint(tmp_path: Path) -> None:
    manifest = _inputs(tmp_path, "item")
    target = tmp_path / "output"
    record = api.batch(manifest, target, profile=api.Profile.SOURCE)
    live = record.as_dict()
    summary = record.summary
    assert isinstance(summary, api.BatchSummary)
    durable = summary.as_dict()
    manifest_identity = json.loads((target / ".journal" / "batch.json").read_bytes())
    identity = sha256(json.dumps(manifest_identity, sort_keys=True).encode("utf-8")).hexdigest()

    assert record.schema_version == live["schema_version"] == 4
    assert summary.schema_version == durable["schema_version"] == 4
    assert summary.journal_sha256 == identity
    assert summary.to_bytes() == (target / "batch.json").read_bytes()
    assert durable["items"] == live["items"]
    resumed = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert resumed.summary == summary

    live_validator = Draft202012Validator(read_schema("batch-result"))
    summary_validator = Draft202012Validator(read_schema("batch"))
    live_validator.validate(live)
    summary_validator.validate(durable)
    assert not live_validator.is_valid(durable)
    assert not summary_validator.is_valid(live)
    assert not summary_validator.is_valid({**durable, "journal_sha256": "bad"})


@pytest.mark.parametrize("phase", ["running", "completed"])
@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize("interrupted", [False, True])
def test_summary_failure_retains_the_projection_of_its_own_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str, committed: bool, interrupted: bool
) -> None:
    manifest = _inputs(tmp_path, "item")
    target = tmp_path / "output"
    path = target / "batch.json"
    initial = phase == "running"
    save = _runner.publish_summary

    failure = KeyboardInterrupt() if interrupted else OSError(errno.EIO, "Controlled fault.")

    def fail_sync(directory: Path) -> None:
        assert directory == target
        assert json.loads(path.read_bytes())["status"] == phase
        raise failure

    def fail_replace(_staged: Path, destination: Path) -> Path:
        assert destination == path
        raise failure

    def publish_with_fault(directory: Path, summary: api.BatchSummary) -> None:
        if summary.status != phase:
            return save(directory, summary)
        with monkeypatch.context() as fault:
            if committed:
                fault.setattr(publish, "_sync_directory", fail_sync)
            else:
                fault.setattr(Path, "replace", fail_replace)
            save(directory, summary)

    with monkeypatch.context() as fault:
        fault.setattr(_runner, "publish_summary", publish_with_fault)
        stopped = api.batch(manifest, target, profile=api.Profile.SOURCE)

    assert stopped.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert stopped.status == ("interrupted" if interrupted else "failed")
    assert stopped.summary_failure is not None
    commit, code = {
        (False, False): (api.CommitObservation.UNPUBLISHED, "io-failure"),
        (False, True): (api.CommitObservation.UNKNOWN, "batch-interrupted"),
        (True, False): (api.CommitObservation.COMMITTED, "publication-sync-failed"),
        (True, True): (api.CommitObservation.COMMITTED, "batch-interrupted"),
    }[committed, interrupted]
    assert stopped.summary_failure.code == code
    assert stopped.recovery is not None
    assert stopped.recovery.action is (
        api.RemedyAction.VERIFY_OUTPUT
        if committed and not initial
        else api.RemedyAction.RESUME_BATCH
    )
    if not committed and not initial:
        assert stopped.recovery.detail == (
            "Check whether the final batch summary committed."
            if interrupted
            else "Refresh the final batch summary."
        )
    assert stopped.publications["batch-initial-summary"] is (
        commit if initial else api.CommitObservation.COMMITTED
    )
    assert stopped.publications["batch-summary"] is (
        api.CommitObservation.NOT_REQUESTED if initial else commit
    )
    assert (target / "item").exists() is not initial
    if committed:
        assert stopped.summary is not None
        assert stopped.summary.status == phase
        assert stopped.summary.to_bytes() == path.read_bytes()
    else:
        assert stopped.summary is None
        if initial:
            assert not path.exists()
        else:
            assert json.loads(path.read_bytes())["status"] == "running"

    retained = _durable_files(target)
    resumed = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert resumed.outcome_kind is api.OutcomeKind.PASSED
    assert resumed.summary is not None
    assert resumed.summary.status == "completed"
    assert resumed.summary.to_bytes() == path.read_bytes()
    after = _durable_files(target)
    assert all(
        after[name] == value for name, value in retained.items() if name != Path("batch.json")
    )
    if committed and not initial:
        assert resumed.publications["batch-summary"] is api.CommitObservation.NOT_REQUESTED
        assert after == retained


def _interrupt_summary_handoff(handoff: str, fault: pytest.MonkeyPatch) -> None:
    project = _runner._Execution.project_summary
    calls = []
    summary_phase = _runner._observe_summary_phase
    completed_summary = _runner._completed_summary

    def interrupt_phase_entry(run, phase):
        if not phase.initial:
            raise KeyboardInterrupt
        return summary_phase(run, phase)

    def interrupt_checkpoint_construction(*args, **kwargs):
        calls.append("checkpoint")
        if len(calls) == 1:
            raise KeyboardInterrupt
        return completed_summary(*args, **kwargs)

    def interrupted_projection(execution, record):
        calls.append(record.status)
        if len(calls) == (1 if handoff == "initial" else 2):
            raise KeyboardInterrupt
        return project(execution, record)

    if handoff == "phase-entry":
        fault.setattr(_runner, "_observe_summary_phase", interrupt_phase_entry)
    elif handoff == "checkpoint-construction":
        fault.setattr(_runner, "_completed_summary", interrupt_checkpoint_construction)
    else:
        fault.setattr(_runner._Execution, "project_summary", interrupted_projection)


@pytest.mark.parametrize(
    "handoff", ["initial", "final", "current", "phase-entry", "checkpoint-construction"]
)
def test_summary_preparation_stop_retains_observed_publication_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handoff: str
) -> None:
    manifest = _inputs(tmp_path, "item")
    target = tmp_path / "output"
    path = target / "batch.json"
    current = handoff == "current"
    if current:
        assert api.batch(manifest, target, profile=api.Profile.SOURCE).summary is not None
    with monkeypatch.context() as fault:
        _interrupt_summary_handoff(handoff, fault)
        stopped = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=current)

    assert stopped.status == "interrupted"
    assert stopped.summary is None
    assert stopped.summary_failure is not None
    assert stopped.summary_failure.code == "batch-interrupted"
    assert stopped.publications["batch-root"] is api.CommitObservation.COMMITTED
    assert stopped.publications["batch-summary"] is api.CommitObservation.NOT_REQUESTED
    assert stopped.publications["batch-initial-summary"] is (
        api.CommitObservation.COMMITTED
        if handoff not in {"initial", "current"}
        else api.CommitObservation.NOT_REQUESTED
    )
    if handoff == "initial":
        assert not path.exists()
        assert stopped.remaining_ids == ("item",)
    else:
        assert stopped.items[0].evidence == "item"
        assert not stopped.remaining_ids
        assert json.loads(path.read_bytes())["status"] == ("completed" if current else "running")
    if current:
        assert stopped.recovery is None
    else:
        assert stopped.recovery is not None
        assert stopped.recovery.action is api.RemedyAction.RESUME_BATCH
    before = _durable_files(target)
    resumed = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert resumed.summary
    assert resumed.summary.status == "completed"
    assert resumed.summary.to_bytes() == path.read_bytes()
    after = _durable_files(target)
    assert all(after[name] == value for name, value in before.items() if name != Path("batch.json"))
    if current:
        assert after == before


def test_interrupted_final_handoff_retains_the_confirmed_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _inputs(tmp_path, "item")
    target = tmp_path / "output"
    assemble = _runner._summary_result
    writes = _runner.publish_summary
    statuses = []

    def interrupted_handoff(record, summary, commit, *, initial, write, stop=None):
        if not initial and stop is None:
            assert commit is api.CommitObservation.COMMITTED
            raise KeyboardInterrupt
        return assemble(record, summary, commit, initial=initial, write=write, stop=stop)

    def publish_once(directory, summary):
        statuses.append(summary.status)
        return writes(directory, summary)

    monkeypatch.setattr(_runner, "_summary_result", interrupted_handoff)
    monkeypatch.setattr(_runner, "publish_summary", publish_once)
    result = api.batch(manifest, target, profile=api.Profile.SOURCE)
    assert result.status == "interrupted"
    assert result.publications["batch-summary"] is api.CommitObservation.COMMITTED
    assert result.summary is not None
    assert result.summary.to_bytes() == (target / "batch.json").read_bytes()
    assert result.recovery is not None
    assert result.recovery.action is api.RemedyAction.VERIFY_OUTPUT
    assert statuses == ["running", "completed"]


@pytest.mark.parametrize("pending", [False, True])
def test_capture_cleanup_interrupt_keeps_the_established_summary_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pending: bool
) -> None:
    manifest = _inputs(tmp_path, "item")
    target = tmp_path / "output"
    original_capture = _runner.capture_source
    original_write = _runner.publish_summary

    @contextmanager
    def interrupt_capture_cleanup(path, **kwargs):
        with original_capture(path, **kwargs) as snapshot:
            yield snapshot
        if path == manifest:
            raise KeyboardInterrupt

    def stop_after_initial(directory: Path, summary: api.BatchSummary) -> None:
        original_write(directory, summary)
        if pending and summary.status == "running":
            raise publish.PublicationInterruption(directory / "batch.json")

    with monkeypatch.context() as fault:
        fault.setattr(_runner, "capture_source", interrupt_capture_cleanup)
        fault.setattr(_runner, "publish_summary", stop_after_initial)
        stopped = api.batch(manifest, target, profile=api.Profile.SOURCE)

    assert stopped.status == "interrupted"
    assert stopped.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert stopped.cleanup_failure is not None
    assert stopped.cleanup_failure.code == "batch-interrupted"
    assert stopped.summary is not None
    assert stopped.summary.status == ("running" if pending else "completed")
    assert stopped.summary.to_bytes() == (target / "batch.json").read_bytes()
    assert stopped.publications["batch-initial-summary"] is api.CommitObservation.COMMITTED
    assert stopped.publications["batch-summary"] is (
        api.CommitObservation.NOT_REQUESTED if pending else api.CommitObservation.COMMITTED
    )
    if pending:
        assert stopped.recovery is not None
        assert stopped.recovery.action is api.RemedyAction.RESUME_BATCH
    else:
        assert stopped.recovery is None
    resumed = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert resumed.summary
    assert resumed.summary.status == "completed"


def test_cancelled_checkpoint_scan_has_no_public_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _inputs(tmp_path, "first", "second")
    target = tmp_path / "output"
    initial = api.batch(manifest, target, profile=api.Profile.SOURCE)
    assert initial.summary is not None
    before = _durable_files(target)
    verify = _runner.verified_run

    def stop_before_second(directory: Path, **binding):
        if directory.name == "second":
            raise KeyboardInterrupt
        return verify(directory, **binding)

    monkeypatch.setattr(_runner, "verified_run", stop_before_second)
    stopped = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert [item.evidence for item in stopped.items] == ["first"]
    assert stopped.unmeasured_ids == ("second",)
    assert stopped.summary is None
    assert _durable_files(target) == before


def test_foreign_summary_with_identical_topology_keeps_its_bytes(tmp_path: Path, capsys) -> None:
    manifest, target = _batch(tmp_path, "target")
    _, donor = _batch(tmp_path, "donor", missing_title=True)
    own = json.loads((target / "batch.json").read_bytes())
    foreign = (donor / "batch.json").read_bytes()
    parsed = json.loads(foreign)

    def topology(record):
        return record["profile"], record["warning_policy"], [item["id"] for item in record["items"]]

    assert topology(own) == topology(parsed)
    assert own["journal_sha256"] != parsed["journal_sha256"]
    (target / "batch.json").write_bytes(foreign)
    before = _durable_files(target)
    assert main([*_arguments(manifest, target), "--resume"]) == 4
    frame = json.loads(capsys.readouterr().out)
    assert frame["kind"] == "result"
    assert frame["payload"]["failure"]["code"] == "output-occupied"
    assert "belongs to a different journal" in frame["payload"]["failure"]["message"]
    assert frame["payload"]["items"][0]["evidence"] == "item"
    assert frame["payload"]["recovery"] is None
    assert frame["publications"]["batch-summary"] == "not-requested"
    assert _durable_files(target) == before


@pytest.mark.parametrize(
    ("version", "message"),
    [(3, "unbound version 3"), (4.0, "unsupported format")],
)
def test_unbound_predecessor_and_noninteger_version_refuse_without_writes(
    tmp_path: Path, version: int | float, message: str
) -> None:
    manifest, target = _batch(tmp_path, "target")
    summary = target / "batch.json"
    old = json.loads(summary.read_bytes())
    old["schema_version"] = version
    if type(version) is int:
        del old["journal_sha256"]
    summary.write_text(json.dumps(old), encoding="utf-8")
    before = _durable_files(target)
    refused = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert refused.outcome_kind is api.OutcomeKind.USAGE_ERROR
    assert refused.failure is not None
    assert message in refused.failure.message
    assert refused.recovery is None
    assert refused.summary is None
    assert refused.publications["batch-summary"] == "not-requested"
    assert _durable_files(target) == before


def test_current_bound_summary_is_not_rewritten_on_healthy_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, target = _batch(tmp_path, "target")
    before = _durable_files(target)

    def unexpected_write(*_args, **_kwargs) -> None:
        pytest.fail("A current summary and finalized journal need no durable writes.")

    monkeypatch.setattr(_runner, "publish_summary", unexpected_write)
    resumed = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert resumed.status == "completed"
    assert resumed.summary is not None
    assert resumed.summary.to_bytes() == (target / "batch.json").read_bytes()
    assert resumed.publications["batch-summary"] == "not-requested"
    assert _durable_files(target) == before


def test_foreign_summary_discovered_at_commit_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, target = _batch(tmp_path, "target")
    _, donor = _batch(tmp_path, "donor", missing_title=True)
    summary = target / "batch.json"
    original_publish = _summary.publish_bytes
    foreign = (donor / "batch.json").read_bytes()

    def install_foreign(destination: Path, payload: bytes, **kwargs):
        assert destination == summary
        summary.write_bytes(foreign)
        return original_publish(destination, payload, **kwargs)

    previous = json.loads(summary.read_bytes())
    previous["status"] = "running"
    summary.write_text(json.dumps(previous), encoding="utf-8")
    monkeypatch.setattr(_summary, "publish_bytes", install_foreign)
    refused = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    assert refused.summary_failure is not None
    assert refused.summary_failure.code == "output-occupied"
    assert refused.recovery is None
    assert refused.summary is None
    assert refused.publications["batch-summary"] == "unpublished"
    assert summary.read_bytes() == foreign


def test_summary_reader_and_writer_apply_the_same_exact_byte_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, target = _batch(tmp_path, "target")
    current = (target / "batch.json").read_bytes()
    record = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    summary = record.summary
    assert summary is not None
    adjacent = tmp_path / "adjacent"
    adjacent.mkdir()
    monkeypatch.setattr(_summary, "MAX_SUMMARY_BYTES", len(current) - 1)
    with pytest.raises(api.IoFailure, match="size limit"):
        _summary.publish_summary(adjacent, summary)
    with pytest.raises(api.OutputOccupied, match="unsafe"):
        _summary.observe_summary(target, summary)
    assert not (adjacent / "batch.json").exists()
    assert (target / "batch.json").read_bytes() == current

    monkeypatch.setattr(_summary, "MAX_SUMMARY_BYTES", len(current))
    _summary.publish_summary(adjacent, summary)
    assert _summary.observe_summary(adjacent, summary) is _summary.SummaryCheckpoint.CURRENT
    assert (adjacent / "batch.json").read_bytes() == current
