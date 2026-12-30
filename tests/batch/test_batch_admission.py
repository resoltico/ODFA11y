# SPDX-License-Identifier: AGPL-3.0-only
"""Retained evidence admission and checkpoint-only batch continuation."""

import importlib
from pathlib import Path

import pytest

from odfa11y import api, publish
from odfa11y.progress import Step, StepState
from tests.batch.test_batch_reconciliation import _durable_files, _inputs

runner = importlib.import_module("odfa11y.batch.execute")


@pytest.fixture
def paths(tmp_path: Path) -> tuple[Path, Path]:
    return _inputs(tmp_path, "first", "second"), tmp_path / "out"


@pytest.mark.parametrize(
    ("phase", "detail"),
    [
        ("rename", "terminal journal entry"),
        ("retire", "workspace to retire"),
        ("summary", "final batch summary"),
    ],
)
def test_checkpoint_only_resume_never_reruns_published_items(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, phase: str, detail: str
) -> None:
    manifest, output = paths
    rename, retire = publish._rename_exclusive, runner._retire_workspace

    def stop_after_rename(staged, destination):
        rename(staged, destination)
        if destination == output / "second":
            raise KeyboardInterrupt

    def stop_at_retirement(workspace, binding, finished):
        if workspace.name == "second.work" and phase == "retire":
            raise KeyboardInterrupt
        retire(workspace, binding, finished)
        if workspace.name == "second.work" and phase == "summary":
            raise KeyboardInterrupt

    with monkeypatch.context() as fault:
        if phase == "rename":
            fault.setattr(publish, "_rename_exclusive", stop_after_rename)
        else:
            fault.setattr(runner, "_retire_workspace", stop_at_retirement)
        stopped = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert stopped.status == "interrupted"
    assert stopped.remaining_ids == ()
    assert [item.evidence for item in stopped.items] == ["first", "second"]
    assert stopped.recovery is not None
    assert stopped.recovery.action is api.RemedyAction.RESUME_BATCH
    assert stopped.recovery.detail is not None
    assert detail in stopped.recovery.detail
    before = [_durable_files(output / item) for item in ("first", "second")]

    def no_item(*_args, **_kwargs) -> None:
        pytest.fail("Checkpoint-only resume cannot rerun published items.")

    monkeypatch.setattr(runner, "_run_item", no_item)
    result = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert result.status == "completed"
    assert result.recovery is None
    assert (output / ".journal" / "second.terminal.json").is_file()
    assert not (output / ".journal" / "second.work").exists()
    assert [_durable_files(output / item) for item in ("first", "second")] == before


def _stage_last(manifest: Path, output: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    move = runner.publish_directory

    def stop_before_move(staged, destination, **kwargs):
        if destination == output / "second":
            raise KeyboardInterrupt
        return move(staged, destination, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(runner, "publish_directory", stop_before_move)
        stopped = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert stopped.remaining_ids == ("second",)
    return output / ".journal" / "second.work" / "bundle"


@pytest.mark.parametrize("staged", [False, True])
def test_retained_budget_admits_exact_bytes_and_counts_staged_evidence_once(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, staged: bool
) -> None:
    manifest, output = paths
    second = _stage_last(manifest, output, monkeypatch) if staged else output / "second"
    if not staged:
        assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    before = _durable_files(output)
    retained = sum(
        len(facts[2])
        for path in (output / "first", second)
        for facts in _durable_files(path).values()
    )
    refused = api.batch(
        manifest, output, profile=api.Profile.SOURCE, resume=True, evidence_bytes=retained - 1
    )
    assert refused.publications["batch-summary"] == "not-requested"
    assert refused.recovery is not None
    assert refused.recovery.detail is not None
    assert f"at least {retained} bytes" in refused.recovery.detail
    assert _durable_files(output) == before

    verified = runner._verified
    seen = []

    def count(path, *args, **kwargs):
        seen.append(path)
        return verified(path, *args, **kwargs)

    monkeypatch.setattr(runner, "_verified", count)
    result = api.batch(
        manifest, output, profile=api.Profile.SOURCE, resume=True, evidence_bytes=retained
    )
    assert result.status == "completed"
    assert seen == [output / "first", second]
    assert _durable_files(output / "second") == {
        name.relative_to(second.relative_to(output)): facts
        for name, facts in before.items()
        if name.is_relative_to(second.relative_to(output))
    }


@pytest.mark.parametrize("mutation", ["file", "namespace"])
def test_changed_stage_must_be_verified_again_before_promotion(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, mutation: str
) -> None:
    manifest, output = paths
    staged = _stage_last(manifest, output, monkeypatch)
    namespace = staged / "previously-empty"
    namespace.mkdir()
    target = staged / "REVIEW.html" if mutation == "file" else namespace / "foreign"
    summary = (output / "batch.json").read_bytes()
    receipt = (staged.parent / "receipt.json").read_bytes()
    verified = runner._verified
    seen = []

    def count(path, *args, **kwargs):
        seen.append(path)
        return verified(path, *args, **kwargs)

    def mutate(event):
        if (
            event.step == Step.BATCH_ITEM
            and event.state == StepState.RUNNING
            and event.item == "second"
        ):
            target.write_bytes(b"leave this content untouched")

    monkeypatch.setattr(runner, "_verified", count)
    result = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True, observer=mutate)
    assert result.failure is not None
    assert result.failure.code == "output-occupied"
    assert result.recovery is None
    assert result.publications["batch-summary"] == "not-requested"
    assert seen[:3] == [output / "first", staged, staged]
    assert target.read_bytes() == b"leave this content untouched"
    assert not (output / "second").exists()
    assert (staged.parent / "receipt.json").read_bytes() == receipt
    assert (output / "batch.json").read_bytes() == summary
