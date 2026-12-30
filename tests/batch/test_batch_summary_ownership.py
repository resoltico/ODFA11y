# SPDX-License-Identifier: AGPL-3.0-only
"""Durable summary replacement requires the matching journal identity."""

import importlib
import json
from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.cli import main
from tests.batch.test_batch_reconciliation import _arguments, _durable_files, _inputs
from tests.fixtures.plans import plan_header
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
    assert refused.publications["batch-summary"] == "unpublished"
    assert summary.read_bytes() == foreign


def test_summary_reader_and_writer_apply_the_same_exact_byte_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, target = _batch(tmp_path, "target")
    current = (target / "batch.json").read_bytes()
    record = api.batch(manifest, target, profile=api.Profile.SOURCE, resume=True)
    summary = record.summary(json.loads(current)["journal_sha256"])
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
