# SPDX-License-Identifier: AGPL-3.0-only
"""The public batch command uses ordinary pipeline options and exit statuses."""

import json
lazy from pathlib import Path

lazy import pytest

from odfa11y.cli import main
from tests.batch.test_batch import write_batch_file
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt


def test_batch_cli_publishes_json_and_returns_aggregate_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(
        plan_header(tmp_path / "doc.odt")
        + '[decisions."document.metadata"]\ntitle="T"\nlanguage="en"'
    )
    manifest = write_batch_file(
        tmp_path, [("valid", "doc.odt", "plan.toml"), ("bad", "missing.odt", "plan.toml")]
    )
    status = main([
        "--json",
        "batch",
        str(manifest),
        "--output-dir",
        str(tmp_path / "out"),
        "--profile",
        "source",
    ])
    assert status == 3
    captured = capsys.readouterr()
    assert not captured.err
    response = json.loads(captured.out)
    assert response["kind"] == "result"
    assert response["command"] == "batch"
    summary = response["payload"]
    assert summary == json.loads((tmp_path / "out" / "batch.json").read_text())
    assert summary["status"] == "failed"
    assert summary["items"][0]["status"] == "recorded"
    assert str(tmp_path) not in captured.out


def test_batch_cli_text_and_global_validation_have_documented_statuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = write_batch_file(tmp_path, [("one", "missing.odt", "missing.toml")])
    args = ["batch", str(manifest), "--output-dir", str(tmp_path / "out"), "--profile", "source"]
    assert main(args) == 3
    text = capsys.readouterr().out
    assert "Result: failed (exit 3)" in text
    assert "one: refused" in text
    assert "evidence None" in text
    assert main(args) == 4
    assert "must not exist" in capsys.readouterr().err
