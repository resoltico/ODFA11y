# SPDX-License-Identifier: AGPL-3.0-only
"""Batch initialization makes complete recovery state visible in one commit."""

import errno
import importlib
import json
import os
from contextlib import contextmanager
from pathlib import Path

import pytest

from odfa11y import api, publish
from odfa11y.budget import BudgetExceeded
from odfa11y.cli import main
from odfa11y.errors import OutputOccupied
from tests.batch.test_batch import write_batch_file
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt

runner = importlib.import_module("odfa11y.batch.execute")


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path]:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    return write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")]), tmp_path / "out"


def _arguments(manifest: Path, output: Path, *, machine: bool = True) -> list[str]:
    return [
        *(["--json"] if machine else []),
        "batch",
        "run",
        str(manifest),
        "--output-dir",
        str(output),
        "--profile",
        "source",
    ]


@pytest.mark.parametrize("phase", ["journal-write", "journal-limit", "before-rename"])
def test_uncommitted_initialization_has_no_root_or_resume_advice(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys, phase: str
) -> None:
    manifest, output = paths

    def fail_write(_path, _shape, **_kwargs) -> None:
        message = "Controlled immutable identity write failure."
        raise OSError(errno.ENOSPC, message)

    def interrupt(_staged: Path, _destination: Path) -> None:
        raise KeyboardInterrupt

    if phase == "before-rename":
        monkeypatch.setattr(publish, "_rename_exclusive", interrupt)
    elif phase == "journal-limit":
        monkeypatch.setattr(runner, "MAX_JOURNAL_RECORD", 8)
    else:
        monkeypatch.setattr(runner, "write_json", fail_write)
    assert main(_arguments(manifest, output)) == 3
    data = json.loads(capsys.readouterr().out)
    expected = "batch-interrupted" if phase == "before-rename" else "io-failure"
    assert data["payload"]["failure"]["code"] == expected
    assert data["publications"]["batch-root"] == "unpublished"
    assert data["publications"]["batch-initial-summary"] == "not-requested"
    assert data["payload"]["recovery"] is None
    assert not output.exists()
    assert not list(output.parent.glob(".odfa11y-batch-*"))


@pytest.mark.parametrize("boundary", ["rename", "sync"])
def test_committed_initialization_exposes_identity_and_can_resume(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys, boundary: str
) -> None:
    manifest, output = paths
    identity = output / ".journal" / "batch.json"
    rename, sync = publish._rename_exclusive, publish._sync_directory

    def stop_after_rename(staged: Path, destination: Path) -> None:
        rename(staged, destination)
        assert identity.is_file()
        raise KeyboardInterrupt

    def fail_sync(directory: Path) -> None:
        if directory == output.parent and identity.is_file():
            message = "Controlled root synchronization failure."
            raise OSError(errno.EIO, message)
        sync(directory)

    with monkeypatch.context() as phase:
        if boundary == "rename":
            phase.setattr(publish, "_rename_exclusive", stop_after_rename)
        else:
            phase.setattr(publish, "_sync_directory", fail_sync)
        assert main(_arguments(manifest, output)) == 3
    stopped = json.loads(capsys.readouterr().out)
    expected = "batch-interrupted" if boundary == "rename" else "publication-sync-failed"
    assert stopped["payload"]["failure"]["code"] == expected
    assert stopped["publications"]["batch-root"] == "committed"
    assert stopped["publications"]["batch-initial-summary"] == "not-requested"
    assert stopped["payload"]["recovery"]["action"] == "resume-batch"
    assert not (output / "batch.json").exists()
    assert not (output / "one").exists()
    original = identity.read_bytes()
    assert main([*_arguments(manifest, output), "--resume"]) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["publications"]["batch-root"] == "committed"
    assert resumed["payload"]["items"][0]["status"] == "recorded"
    assert identity.read_bytes() == original
    assert api.verify_evidence(output / "one").completeness == "passed"


def test_racing_empty_root_is_never_replaced(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, output = paths
    rename = publish._rename_exclusive
    identities = []

    def occupy_before_rename(staged: Path, destination: Path) -> None:
        destination.mkdir()
        identities.append(destination.stat())
        rename(staged, destination)

    monkeypatch.setattr(publish, "_rename_exclusive", occupy_before_rename)
    with pytest.raises(OutputOccupied, match="must not exist"):
        api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert os.path.samestat(identities[0], output.stat())
    assert not list(output.iterdir())
    assert not list(output.parent.glob(".odfa11y-batch-*"))


def test_fresh_publisher_preserves_resume_that_won_journal_ownership(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, output = paths
    write = runner.publish_directory
    prior = []

    def resume_first(staged: Path, destination: Path, *, exclusive: bool = False) -> None:
        write(staged, destination, exclusive=exclusive)
        if destination == output:
            resumed = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
            assert resumed.items[0].status == "recorded"
            prior.append((output / "batch.json").read_bytes())

    monkeypatch.setattr(runner, "publish_directory", resume_first)
    fresh = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert fresh.publications["batch-root"] == "committed"
    assert fresh.publications["batch-initial-summary"] == "not-requested"
    assert (output / "batch.json").read_bytes() == prior[0]


def test_late_item_collision_retains_root_without_inviting_resume(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, output = paths
    write = runner.publish_directory

    def occupy_item(staged: Path, destination: Path, *, exclusive: bool = False) -> None:
        write(staged, destination, exclusive=exclusive)
        if destination == output:
            target = output / "one"
            target.mkdir()
            (target / "foreign").write_bytes(b"belongs to another writer")

    monkeypatch.setattr(runner, "publish_directory", occupy_item)
    result = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert result.failure is not None
    assert result.failure.code == "output-occupied"
    assert result.publications["batch-root"] == "committed"
    assert result.publications["batch-items"] == "unknown"
    assert result.recovery is None
    assert (output / "one" / "foreign").read_bytes() == b"belongs to another writer"


def test_cleanup_after_returned_batch_preserves_observed_publications(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, output = paths
    capture = runner.capture_source

    @contextmanager
    def fail_cleanup(path, **kwargs):
        with capture(path, **kwargs) as snapshot:
            yield snapshot
        if path == manifest:
            message = "Controlled input capture cleanup failure."
            raise OSError(errno.EIO, message)

    monkeypatch.setattr(runner, "capture_source", fail_cleanup)
    record = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert record.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert record.failure is None
    assert record.cleanup_failure is not None
    assert "Batch cleanup failed" in record.cleanup_failure.message
    assert record.publications["batch-root"] == "committed"
    assert record.publications["batch-items"] == "committed"
    assert record.publications["batch-summary"] == "committed"
    assert api.verify_evidence(output / "one").completeness == "passed"


def test_stopped_batch_retains_first_item_when_reconciliation_meets_foreign_output(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    manifest, output = paths
    manifest = write_batch_file(
        manifest.parent, [("one", "doc.odt", "plan.toml"), ("two", "doc.odt", "plan.toml")]
    )
    run_item = runner._run_item
    foreign = output / "two" / "foreign"

    def occupy_during_run(prepared, workspace, target, binding, **kwargs):
        if target.name == "two":
            target.mkdir()
            foreign.write_bytes(b"belongs to another writer")
            message = "Controlled budget expiry before item publication."
            raise BudgetExceeded(message)
        return run_item(prepared, workspace, target, binding, **kwargs)

    monkeypatch.setattr(runner, "_run_item", occupy_during_run)
    assert main(_arguments(manifest, output)) == 3
    stopped = json.loads(capsys.readouterr().out)
    assert stopped["publications"]["batch-root"] == "committed"
    assert stopped["publications"]["batch-items"] == "committed"
    assert stopped["payload"]["failure"]["code"] == "output-occupied"
    assert "promotion receipt" in stopped["payload"]["failure"]["message"]
    assert any("budget expiry" in detail for detail in stopped["payload"]["failure"]["problems"])
    assert stopped["payload"]["recovery"] is None
    assert api.verify_evidence(output / "one").completeness == "passed"
    assert foreign.read_bytes() == b"belongs to another writer"
