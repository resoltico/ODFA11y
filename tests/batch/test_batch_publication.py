# SPDX-License-Identifier: AGPL-3.0-only
"""Fresh batch products never replace a destination introduced after preflight."""

import os
from pathlib import Path

import pytest

from odfa11y import api, publish
from tests.batch.test_batch import write_batch_file
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt


@pytest.fixture
def batch_paths(tmp_path: Path) -> tuple[Path, Path]:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    return write_batch_file(tmp_path, [("one", source.name, plan.name)]), tmp_path / "out"


def _occupy_at_rename(destination: Path, monkeypatch: pytest.MonkeyPatch) -> list[os.stat_result]:
    rename = publish._rename_exclusive
    foreign = []

    def collide(staged: Path, target: Path) -> None:
        if target == destination:
            target.mkdir()
            foreign.append(target.stat())
        rename(staged, target)

    monkeypatch.setattr(publish, "_rename_exclusive", collide)
    return foreign


def test_plan_generation_refuses_a_late_empty_directory(
    batch_paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, output = batch_paths
    foreign = _occupy_at_rename(output, monkeypatch)
    result = api.bulk_plan(manifest, output)
    assert result.outcome_kind is api.OutcomeKind.USAGE_ERROR
    assert result.commit_observation == "unpublished"
    assert result.written == ()
    assert result.failure is not None
    assert result.failure.remedy == api.Remedy(api.RemedyAction.CHOOSE_BATCH_ROOT, output.name)
    assert os.path.samestat(foreign[0], output.stat())
    assert list(output.iterdir()) == []


def _leave_staged(manifest: Path, output: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rename = publish._rename_exclusive

    def stop(staged: Path, target: Path) -> None:
        if target == output / "one":
            raise KeyboardInterrupt
        rename(staged, target)

    with monkeypatch.context() as patch:
        patch.setattr(publish, "_rename_exclusive", stop)
        result = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert result.failure is not None
    assert result.failure.code == "batch-interrupted"


@pytest.mark.parametrize("resume", [False, True])
def test_item_promotion_preserves_a_late_empty_directory_and_the_receipt(
    batch_paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, resume: bool
) -> None:
    manifest, output = batch_paths
    if resume:
        _leave_staged(manifest, output, monkeypatch)
    final = output / "one"
    workspace = output / ".journal/one.work"
    receipt = workspace / "receipt.json"
    original_receipt = receipt.read_bytes() if receipt.exists() else None
    with monkeypatch.context() as patch:
        foreign = _occupy_at_rename(final, patch)
        result = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=resume)
    assert result.outcome_kind is api.OutcomeKind.USAGE_ERROR
    assert result.recovery is None
    assert os.path.samestat(foreign[0], final.stat())
    assert list(final.iterdir()) == []
    assert receipt.is_file()
    if original_receipt is not None:
        assert receipt.read_bytes() == original_receipt
    assert api.verify_evidence(workspace / "bundle").completeness == "passed"

    original_manifest = (workspace / "bundle/manifest.json").read_bytes()
    final.rmdir()
    repaired = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert repaired.items[0].status == "recorded"
    assert (final / "manifest.json").read_bytes() == original_manifest


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("valid", [False, True])
def test_promotion_discovers_only_a_valid_committed_race_winner(
    batch_paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, resume: bool, valid: bool
) -> None:
    manifest, output = batch_paths
    if resume:
        _leave_staged(manifest, output, monkeypatch)
    final = output / "one"
    rename = publish._rename_exclusive
    moved = []

    def win(staged: Path, target: Path) -> None:
        if target == final:
            rename(staged, target)
            if not valid:
                (target / "REVIEW.html").unlink()
            moved.append(target.stat())
        rename(staged, target)

    monkeypatch.setattr(publish, "_rename_exclusive", win)
    result = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=resume)
    assert os.path.samestat(moved[0], final.stat())
    if valid:
        assert result.items[0].status == "recorded"
        assert api.verify_evidence(final).completeness == "passed"
        assert (output / ".journal/one.terminal.json").is_file()
    else:
        assert result.outcome_kind is api.OutcomeKind.USAGE_ERROR
        assert result.recovery is None
        assert not (final / "REVIEW.html").exists()
        assert (output / ".journal/one.work/receipt.json").is_file()
