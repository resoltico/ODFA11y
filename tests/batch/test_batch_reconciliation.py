# SPDX-License-Identifier: AGPL-3.0-only
"""Batch resume verifies checkpoints before mutating durable output."""

import errno
import importlib
import json
from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.cli import main
from tests.batch.test_batch import write_batch_file
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt

runner = importlib.import_module("odfa11y.batch.execute")


def _inputs(root: Path, *identities: str) -> Path:
    source = make_minimal_odt(root / "doc.odt")
    (root / "plan.toml").write_text(plan_header(source))
    return write_batch_file(root, [(identity, "doc.odt", "plan.toml") for identity in identities])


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


def _durable_files(root: Path) -> dict[Path, tuple[int, int, bytes]]:
    return {
        path.relative_to(root): (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
        for path in root.rglob("*")
        if path.is_file() and path.name != "owner.lock"
    }


@pytest.mark.parametrize("machine", [False, True])
def test_resume_repairs_failed_final_summary_without_running_an_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, machine: bool
) -> None:
    manifest = _inputs(tmp_path, "first", "second")
    output = tmp_path / "out"
    original = runner.BatchRecord.publish

    def fail_final(record, target) -> None:
        if all(item.evidence is not None for item in record.items):
            message = "Controlled final summary write failure."
            raise OSError(errno.ENOSPC, message)
        original(record, target)

    with monkeypatch.context() as fault:
        fault.setattr(runner.BatchRecord, "publish", fail_final)
        assert main(_arguments(manifest, output, machine=machine)) == 3
    response = capsys.readouterr().out
    if machine:
        stopped = json.loads(response)
        assert stopped["publications"]["batch-summary"] == "unpublished"
        assert stopped["payload"]["remaining_ids"] == []
        assert stopped["payload"]["recovery"]["action"] == "resume-batch"
    else:
        assert api.RemedyAction.RESUME_BATCH.meaning in response
        assert "Remaining:" not in response
    summary = output / "batch.json"
    assert json.loads(summary.read_bytes())["status"] == "running"
    before = _durable_files(output)

    def no_item(*_args, **_kwargs) -> None:
        pytest.fail("A final-summary-only repair must preserve both terminal runs.")

    monkeypatch.setattr(runner, "_run_item", no_item)
    repaired = api.batch(manifest, output, profile=api.Profile.SOURCE, resume=True)
    assert repaired.status == "completed"
    assert repaired.recovery is None
    assert repaired.publications["batch-summary"] == "committed"
    assert json.loads(summary.read_bytes())["status"] == "completed"
    after = _durable_files(output)
    assert after.keys() == before.keys()
    assert {path: facts for path, facts in after.items() if path.name != "batch.json"} == {
        path: facts for path, facts in before.items() if path.name != "batch.json"
    }


@pytest.mark.parametrize("damaged", ["first", "last", "only", "after-pending"])
def test_matched_resume_reports_all_verified_siblings_without_mutating_the_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, damaged: str
) -> None:
    identities = ("only",) if damaged == "only" else ("first", "second", "last")
    manifest = _inputs(tmp_path, *identities)
    output = tmp_path / "out"
    original = api.batch(manifest, output, profile=api.Profile.SOURCE)
    assert original.status == "completed"
    if damaged == "after-pending":
        # A first item with neither start nor terminal record must stay
        # pending when independent, later evidence prevents resuming.
        journal = output / ".journal"
        for suffix in ("started", "terminal"):
            (journal / f"first.{suffix}.json").rename(tmp_path / f"parked-{suffix}.json")
        (output / "first").rename(tmp_path / "parked-evidence")
        damaged_id = "last"
    else:
        damaged_id = damaged
    (output / damaged_id / "REVIEW.html").rename(tmp_path / "removed-review.html")
    before = _durable_files(output)

    def no_item(*_args, **_kwargs) -> None:
        pytest.fail("A blocked reconciliation must precede all new item work.")

    monkeypatch.setattr(runner, "_run_item", no_item)
    assert main([*_arguments(manifest, output), "--resume"]) == 4
    result = json.loads(capsys.readouterr().out)
    assert result["kind"] == "result"
    assert result["publications"]["batch-root"] == "committed"
    assert result["publications"]["batch-summary"] == "not-requested"
    assert result["publications"]["batch-items"] == (
        "unknown" if damaged == "only" else "committed"
    )
    payload = result["payload"]
    assert payload["failure"]["code"] == "output-occupied"
    assert payload["failure"]["remedy"] is None
    assert payload["recovery"] is None
    items = {item["id"]: item for item in payload["items"]}
    assert items[damaged_id]["error"]["code"] == "output-occupied"
    assert items[damaged_id]["error"]["remedy"] is None
    assert items[damaged_id]["status"] == "refused"
    assert items[damaged_id]["evidence"] is None
    pending = ["first"] if damaged == "after-pending" else []
    assert payload["remaining_ids"] == payload["pending_ids"] == pending
    for sibling in set(identities) - {damaged_id, *pending}:
        assert items[sibling]["status"] == "recorded"
        assert items[sibling]["evidence"] == sibling
        assert api.verify_evidence(output / sibling).completeness == "passed"
    assert main([*_arguments(manifest, output, machine=False), "--resume"]) == 4
    rendered = capsys.readouterr().out
    assert f"- {damaged_id}: refused" in rendered
    assert api.RemedyAction.RESUME_BATCH.meaning not in rendered
    assert _durable_files(output) == before


def test_cleanup_blocker_preserves_independently_verified_final_evidence(
    tmp_path: Path, capsys
) -> None:
    manifest = _inputs(tmp_path, "first", "second")
    output = tmp_path / "out"
    assert api.batch(manifest, output, profile=api.Profile.SOURCE).status == "completed"
    workspace = output / ".journal" / "first.work"
    workspace.mkdir()
    foreign = workspace / "foreign"
    foreign.write_bytes(b"leave this unrelated content intact")
    before = _durable_files(output)
    assert main([*_arguments(manifest, output), "--resume"]) == 4
    result = json.loads(capsys.readouterr().out)
    assert result["publications"]["batch-items"] == "committed"
    assert result["publications"]["batch-summary"] == "not-requested"
    payload = result["payload"]
    first, second = payload["items"]
    assert first["status"] == second["status"] == "recorded"
    assert first["evidence"] == "first"
    assert second["evidence"] == "second"
    assert first["error"]["code"] == payload["failure"]["code"] == "output-occupied"
    assert "workspace" in first["error"]["message"]
    assert payload["recovery"] is None
    assert api.verify_evidence(output / "first").completeness == "passed"
    assert _durable_files(output) == before
