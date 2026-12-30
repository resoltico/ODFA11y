# SPDX-License-Identifier: AGPL-3.0-only
"""Retained checkpoint observations must outlive a stopped invocation."""

import errno
import importlib
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.cli import main
from tests.batch.test_batch_reconciliation import _arguments, _durable_files, _inputs

runner = importlib.import_module("odfa11y.batch.execute")
integrity = importlib.import_module("odfa11y.evidence.manifest")


@pytest.mark.parametrize("stopped", ["first", "second", "third"])
def test_stopped_scan_preserves_prefix_without_reading_any_later_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, stopped: str
) -> None:
    ids = ("first", "second", "third")
    manifest = _inputs(tmp_path, *ids)
    output = tmp_path / "out"
    assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    before = _durable_files(output)
    hash_body = integrity.source_digest
    reads = []

    def interrupted_hash(path: Path, *args, **kwargs):
        relative = path.relative_to(output)
        reads.append(relative)
        if relative.parts[0] == stopped:
            raise KeyboardInterrupt
        return hash_body(path, *args, **kwargs)

    def no_more_reads(*_args, **_kwargs) -> None:
        pytest.fail("A cancelled scan cannot inspect the summary or execute any item.")

    monkeypatch.setattr(integrity, "source_digest", interrupted_hash)
    monkeypatch.setattr(runner, "observe_summary", no_more_reads)
    monkeypatch.setattr(runner, "_process_item", no_more_reads)
    assert main([*_arguments(manifest, output), "--resume"]) == 3
    frame = json.loads(capsys.readouterr().out)
    offset = ids.index(stopped)
    payload = frame["payload"]
    assert [item["id"] for item in payload["items"]] == list(ids[:offset])
    assert [item["status"] for item in payload["items"]] == ["recorded"] * offset
    assert payload["unmeasured_ids"] == list(ids[offset:])
    assert payload["pending_ids"] == payload["remaining_ids"] == []
    assert payload["failure"]["code"] == "batch-interrupted"
    assert payload["recovery"]["action"] == "resume-batch"
    publications = frame["publications"]
    assert publications["batch-root"] == "committed"
    assert publications["batch-summary"] == "not-requested"
    assert publications["batch-items"] == ("committed" if offset else "unknown")
    assert len(set(reads)) == len(reads)
    assert reads[-1].parts[0] == stopped
    assert {path.parts[0] for path in reads} == set(ids[: offset + 1])
    assert _durable_files(output) == before


@pytest.mark.parametrize("historical", ["missing", "stale", "current"])
@pytest.mark.parametrize("unfinished", ["none", "terminal", "retirement"])
def test_no_advance_interrupt_preserves_existing_summary_and_its_obligations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, historical: str, unfinished: str
) -> None:
    manifest = _inputs(tmp_path, "first", "second")
    output = tmp_path / "out"
    publish = runner.publish_summary
    running = []

    def observe_initial(directory: Path, summary) -> None:
        if summary.status == "running":
            running.append(summary.to_bytes())
        publish(directory, summary)

    with monkeypatch.context() as setup:
        setup.setattr(runner, "publish_summary", observe_initial)
        assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    summary = output / "batch.json"
    if historical == "missing":
        summary.unlink()
    elif historical == "stale":
        summary.write_bytes(running[0])
    journal = output / ".journal"
    terminal = journal / "second.terminal.json"
    if unfinished != "none":
        workspace = journal / "second.work"
        workspace.mkdir()
        (workspace / "receipt.json").write_bytes(terminal.read_bytes())
        if unfinished == "terminal":
            terminal.unlink()

    def interrupt_before_item(*_args, **_kwargs) -> None:
        raise KeyboardInterrupt

    before = _durable_files(output)
    with monkeypatch.context() as fault:
        fault.setattr(runner, "_process_item", interrupt_before_item)
        stopped = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert stopped.status == "interrupted"
    assert stopped.summary is None
    assert stopped.publications["batch-summary"] == "not-requested"
    assert stopped.remaining_ids == stopped.unmeasured_ids == ()
    assert [item.evidence for item in stopped.items] == ["first", "second"]
    if unfinished == "none" and historical == "current":
        assert stopped.recovery is None
    else:
        assert stopped.recovery is not None
        assert stopped.recovery.action is api.RemedyAction.RESUME_BATCH
        assert stopped.recovery.detail is not None
        expected_detail = {
            "none": "Refresh the final batch summary",
            "terminal": "terminal journal entry",
            "retirement": "authenticated workspace",
        }[unfinished]
        assert expected_detail in stopped.recovery.detail
    assert _durable_files(output) == before

    def no_rerun(*_args, **_kwargs) -> None:
        pytest.fail("Resume may finalize checkpoints without rerunning recorded evidence.")

    monkeypatch.setattr(runner, "_run_item", no_rerun)
    repaired = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert repaired.status == "completed"
    assert repaired.recovery is None
    assert json.loads(summary.read_bytes())["schema_version"] == 4
    assert terminal.is_file()
    assert not (journal / "second.work").exists()


@pytest.mark.parametrize("obstruction", ["foreign-file", "foreign-batch", "directory"])
def test_unsafe_summary_leaf_blocks_advancement_and_preserves_verified_items(
    tmp_path: Path, obstruction: str
) -> None:
    manifest = _inputs(tmp_path, "first", "second")
    output = tmp_path / "out"
    assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    summary = output / "batch.json"
    if obstruction == "foreign-file":
        summary.write_bytes(b"These bytes belong to another application.")
    elif obstruction == "foreign-batch":
        foreign = json.loads(summary.read_bytes())
        foreign["items"][0]["id"] = "alien"
        summary.write_text(json.dumps(foreign))
    else:
        summary.unlink()
        summary.mkdir()
        (summary / "foreign").write_bytes(b"Do not overwrite this directory.")
    before = _durable_files(output)
    outcome = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert outcome.failure is not None
    assert outcome.failure.code == "output-occupied"
    assert outcome.recovery is None
    assert [item.evidence for item in outcome.items] == ["first", "second"]
    assert outcome.publications["batch-summary"] == "not-requested"
    assert _durable_files(output) == before


def test_stop_between_items_preserves_the_measured_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _inputs(tmp_path, "first", "second", "third")
    output = tmp_path / "out"
    assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    before = _durable_files(output)
    original_digest = runner.digest_of
    original_verify = runner._verified
    read = []

    def interrupted_binding(value):
        if value.get("id") == "second" and "batch" in value:
            raise KeyboardInterrupt
        return original_digest(value)

    def verify(path, *args, **kwargs):
        read.append(path.name)
        return original_verify(path, *args, **kwargs)

    monkeypatch.setattr(runner, "digest_of", interrupted_binding)
    monkeypatch.setattr(runner, "_verified", verify)
    result = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert result.status == "interrupted"
    assert [item.evidence for item in result.items] == ["first"]
    assert result.unmeasured_ids == ("second", "third")
    assert result.pending_ids == result.remaining_ids == ()
    assert read == ["first"]
    assert _durable_files(output) == before


@pytest.mark.parametrize(
    ("conflict", "cleanup", "exit_code"),
    [
        (True, None, 4),
        (False, "io-failure", 3),
        (True, "io-failure", 3),
        (False, "batch-interrupted", 3),
        (True, "batch-interrupted", 3),
    ],
)
def test_cleanup_failure_has_independent_diagnostic_and_effective_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys,
    *,
    conflict: bool,
    cleanup: str | None,
    exit_code: int,
) -> None:
    manifest = _inputs(tmp_path, "first", "second")
    output = tmp_path / "out"
    assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    if conflict:
        (output / "second" / "REVIEW.html").rename(tmp_path / "removed.html")
    before = _durable_files(output)
    original_capture = runner.capture_source
    at_cleanup = []

    @contextmanager
    def fail_capture_cleanup(path, **kwargs):
        with original_capture(path, **kwargs) as snapshot:
            yield snapshot
        if cleanup and path == manifest:
            at_cleanup.append(_durable_files(output))
            if cleanup == "batch-interrupted":
                raise KeyboardInterrupt
            message = "Controlled private capture cleanup failure."
            raise OSError(errno.EIO, message)

    monkeypatch.setattr(runner, "capture_source", fail_capture_cleanup)
    assert main([*_arguments(manifest, output), "--resume"]) == exit_code
    frame = json.loads(capsys.readouterr().out)
    payload = frame["payload"]
    assert frame["outcome_kind"] == ("execution-failure" if cleanup else "usage-error")
    assert payload["items"][0]["evidence"] == "first"
    assert payload["recovery"] is None
    assert payload["status"] == ("interrupted" if cleanup == "batch-interrupted" else "failed")
    if conflict:
        assert payload["failure"]["code"] == "output-occupied"
        assert payload["failure"]["outcome_kind"] == "usage-error"
        assert payload["items"][1]["error"]["code"] == "output-occupied"
        assert _durable_files(output) == before
    else:
        assert payload["failure"] is None
        assert payload["items"][1]["evidence"] == "second"
    if cleanup:
        assert payload["cleanup_failure"]["code"] == cleanup
        assert payload["cleanup_failure"]["outcome_kind"] == "execution-failure"
        assert (
            "interrupted" if cleanup == "batch-interrupted" else "private capture cleanup"
        ) in payload["cleanup_failure"]["message"]
        assert _durable_files(output) == at_cleanup[0]
    else:
        assert payload["cleanup_failure"] is None


def test_stop_after_initial_summary_does_not_publish_a_second_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _inputs(tmp_path, "first")
    output = tmp_path / "out"
    request = api.CancelRequest()
    original_publish = runner.publish_summary
    exposed = []

    def commit_then_request(directory, summary, **options):
        original_publish(directory, summary, **options)
        exposed.append(summary)
        request.request()

    with monkeypatch.context() as fault:
        fault.setattr(runner, "publish_summary", commit_then_request)
        stopped = api.batch(manifest, output, profile=api.Profile.SOURCE, checkpoint=request.check)
    assert stopped.status == "interrupted"
    assert stopped.summary is not None
    assert stopped.summary == exposed[0]
    assert len(exposed) == 1
    assert stopped.summary.status == "running"
    assert stopped.summary.to_bytes() == (output / "batch.json").read_bytes()
    assert stopped.publications["batch-initial-summary"] is api.CommitObservation.COMMITTED
    assert stopped.publications["batch-summary"] is api.CommitObservation.NOT_REQUESTED
    assert stopped.remaining_ids == ("first",)
    assert not (output / "first").exists()

    resumed = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert resumed.outcome_kind is api.OutcomeKind.PASSED


def test_requested_stop_and_failed_capture_cleanup_retain_completed_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = _inputs(tmp_path, "first")
    output = tmp_path / "out"
    request = api.CancelRequest()
    original_capture = runner.capture_source

    @contextmanager
    def fail_capture_cleanup(path, **kwargs):
        with original_capture(path, **kwargs) as snapshot:
            yield snapshot
        if path == manifest:
            request.request()
            message = "Controlled private capture cleanup failure."
            raise OSError(errno.EIO, message)

    monkeypatch.setattr(runner, "capture_source", fail_capture_cleanup)
    result = api.batch(manifest, output, profile=api.Profile.SOURCE, checkpoint=request.check)
    assert request.observed
    assert result.status == "interrupted"
    assert result.summary is not None
    assert result.summary.to_bytes() == (output / "batch.json").read_bytes()
    assert result.publications["batch-summary"] is api.CommitObservation.COMMITTED
    assert result.cleanup_failure is not None
    assert "private capture cleanup" in result.cleanup_failure.message
    assert result.cleanup_failure.problems == ("Command interrupted.",)
    assert result.recovery is None


def test_item_cleanup_failure_contributes_without_reclassifying_verified_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    manifest = _inputs(tmp_path, "first", "second", "third")
    output = tmp_path / "out"
    assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    (output / "second" / "REVIEW.html").rename(tmp_path / "removed.html")
    before = _durable_files(output)
    original_retirement = runner._check_retirement

    def unreadable_workspace(workspace, *args, **kwargs):
        if workspace.name == "first.work":
            message = "Controlled workspace inspection failure."
            raise PermissionError(errno.EACCES, message)
        return original_retirement(workspace, *args, **kwargs)

    monkeypatch.setattr(runner, "_check_retirement", unreadable_workspace)
    assert main([*_arguments(manifest, output), "--resume"]) == 3
    frame = json.loads(capsys.readouterr().out)
    assert frame["outcome_kind"] == "execution-failure"
    assert frame["publications"]["batch-summary"] == "not-requested"
    payload = frame["payload"]
    first, second, third = payload["items"]
    assert first["evidence"] == "first"
    assert first["status"] == "recorded"
    assert first["outcome_kind"] == "passed"
    assert first["error"]["outcome_kind"] == "execution-failure"
    assert second["error"]["code"] == payload["failure"]["code"] == "output-occupied"
    assert second["status"] == "refused"
    assert third["evidence"] == "third"
    assert payload["recovery"] is None
    assert _durable_files(output) == before
