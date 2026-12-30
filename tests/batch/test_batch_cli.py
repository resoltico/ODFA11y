# SPDX-License-Identifier: AGPL-3.0-only
"""The public batch command uses ordinary pipeline options and exit statuses."""

import hashlib
import importlib
import json
import tomllib
lazy from pathlib import Path

lazy import pytest

from odfa11y.api import NativeTools, check_plan
from odfa11y.cli import main, transport
from odfa11y.publish import PublicationSyncFailure
from tests.batch.test_batch import write_batch_file
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import assert_cli_schema
from tests.fixtures.writer import make_minimal_odt

_runner = importlib.import_module("odfa11y.batch.execute")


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
        "run",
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
    assert response["command"] == "batch run"
    summary = response["payload"]
    sealed = json.loads((tmp_path / "out" / "batch.json").read_text())
    assert response["outcome_kind"] == sealed.pop("outcome_kind")
    identity = json.loads((tmp_path / "out" / ".journal" / "batch.json").read_bytes())
    assert (
        sealed.pop("journal_sha256")
        == hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
    )
    assert sealed.pop("schema_version") == 4
    assert summary.pop("schema_version") == 4
    assert summary.pop("cleanup_failure") is None
    assert summary.pop("unmeasured_ids") == []
    assert summary == sealed
    assert summary["status"] == "failed"
    assert summary["items"][0]["status"] == "recorded"
    assert str(tmp_path) not in captured.out


def test_batch_cli_text_and_global_validation_have_documented_statuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = write_batch_file(tmp_path, [("one", "missing.odt", "missing.toml")])
    args = [
        "batch",
        "run",
        str(manifest),
        "--output-dir",
        str(tmp_path / "out"),
        "--profile",
        "source",
    ]
    assert main(args) == 3
    text = capsys.readouterr().out
    assert "Batch failed (exit 3)." in text
    assert "one: refused" in text
    assert "no evidence recorded" in text
    assert main(args) == 4
    assert "must not exist" in capsys.readouterr().err


def _unexpected_native(_path: str | Path | None) -> str:
    pytest.fail("Preview and plan generation must not locate native tools.")


@pytest.mark.parametrize("mode", ["preview", "generate-plans"])
@pytest.mark.parametrize(
    "option",
    [
        ("--config", "not-found.toml"),
        ("--profile", "production"),
        ("--warning-policy", "review"),
        ("--pdf-target", "ua1"),
        ("--quiet",),
        ("--wall-time", "10"),
        ("--evidence-bytes", "4096"),
        ("--soffice", "absent-soffice"),
        ("--verapdf", "absent-verapdf"),
        ("--timeout", "120"),
        ("--resume",),
    ],
)
def test_source_only_batch_modes_reject_explicit_execution_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: str, option: tuple[str, ...]
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt", title="")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    manifest = write_batch_file(tmp_path, [("one", source.name, plan.name)])
    files = {path: path.read_bytes() for path in (source, plan, manifest)}
    output = tmp_path / "new-parent" / "plans"
    args = ["--json", "batch", mode, str(manifest), *option]
    if mode == "generate-plans":
        args.extend(["--output-dir", str(output)])
    assert main(args, native_tools=NativeTools(locate=_unexpected_native)) == 4
    captured = capsys.readouterr()
    assert not captured.err
    response = json.loads(captured.out)
    assert response["kind"] == "invocation-error"
    assert response["command"] == f"batch {mode}"
    assert option[0] in response["failure"]["message"]
    assert not output.parent.exists()
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == files


def test_preview_rejects_output_directory_and_generation_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "not-opened.toml"
    output = tmp_path / "new-parent/plans"
    assert main(["batch", "preview", str(manifest), "--output-dir", str(output)]) == 4
    assert "unrecognized arguments: --output-dir" in capsys.readouterr().err
    assert main(["batch", "preview", str(manifest), "--generate-plans"]) == 4
    assert "unrecognized arguments: --generate-plans" in capsys.readouterr().err
    assert not output.parent.exists()


def test_batch_plan_generation_is_native_free_and_preserves_a_colliding_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ODFA11Y_PROFILE", "invalid-execution-profile")
    source = make_minimal_odt(tmp_path / "doc.odt", title="")
    original = source.read_bytes()
    unused_plan = tmp_path / "reviewed.toml"
    manifest = write_batch_file(tmp_path, [("one", source.name, unused_plan.name)])
    output = tmp_path / "plans"
    native = NativeTools(locate=_unexpected_native)
    args = ["--json", "batch", "generate-plans", str(manifest)]
    assert main(args, native_tools=native) == 4
    response = json.loads(capsys.readouterr().out)
    assert response["kind"] == "invocation-error"
    assert "required: --output-dir" in response["failure"]["message"]
    assert not output.exists()

    args.extend(["--output-dir", str(output)])
    assert main(args, native_tools=native) == 0
    response = json.loads(capsys.readouterr().out)
    assert response["command"] == "batch generate-plans"
    assert response["payload"]["written"] == ["one"]
    plan = output / "one.toml"
    assert sorted(output.iterdir()) == [plan]
    assert check_plan(source, plan).answered == 0
    retained = plan.read_bytes()
    assert tomllib.loads(retained.decode())["decisions"]["document.metadata"]["unanswered"]

    assert main(args, native_tools=native) == 4
    refusal = json.loads(capsys.readouterr().out)
    assert refusal["failure"]["code"] == "output-occupied"
    assert plan.read_bytes() == retained
    assert source.read_bytes() == original
    assert not unused_plan.exists()


@pytest.mark.parametrize(
    ("fault", "expected_summary"),
    [
        ("before-commit", "unpublished"),
        ("after-commit", "committed"),
        ("uncertain-interrupt", "unknown"),
    ],
)
def test_batch_encoding_fallback_separates_item_and_summary_publications(
    tmp_path, capsys, monkeypatch, fault, expected_summary
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "output"
    original_publish = _runner.publish_summary

    def publish_summary(target, summary):
        if not summary.items[0].evidence:
            return original_publish(target, summary)
        if fault == "uncertain-interrupt":
            raise KeyboardInterrupt
        message = "Synthetic batch summary publication failure."
        failure = OSError(message)
        if fault == "before-commit":
            raise failure
        original_publish(target, summary)
        raise PublicationSyncFailure(target / "batch.json", failure)

    def fail_encoding(_value):
        message = "Synthetic response encoding failure."
        raise ValueError(message)

    monkeypatch.setattr(_runner, "publish_summary", publish_summary)
    monkeypatch.setattr(transport, "_encode", fail_encoding)
    assert (
        main([
            "--json",
            "batch",
            "run",
            str(manifest),
            "--profile",
            "source",
            "--output-dir",
            str(output),
        ])
        == 3
    )
    frame = assert_cli_schema(capsys.readouterr().out)
    assert frame["kind"] == "internal-failure"
    assert frame["publications"] == {
        "batch-root": "committed",
        "batch-items": "committed",
        "batch-initial-summary": "committed",
        "batch-summary": expected_summary,
    }
    assert frame["next_action"] == "verify-output"
    assert (output / "one" / "manifest.json").is_file()
    summary = json.loads((output / "batch.json").read_bytes())
    assert summary["schema_version"] == 4
    assert "publications" not in summary
    assert (summary["items"][0]["evidence"] == "one") is (fault == "after-commit")


def test_batch_initial_summary_sync_failure_leaves_final_write_not_requested(
    tmp_path, capsys, monkeypatch
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "output"
    original_publish = _runner.publish_summary

    def stop_after_initial(target, summary):
        assert summary.items[0].status == "pending"
        original_publish(target, summary)
        message = "Synthetic initial summary sync failure."
        raise PublicationSyncFailure(target / "batch.json", OSError(message))

    monkeypatch.setattr(_runner, "publish_summary", stop_after_initial)
    assert (
        main([
            "--json",
            "batch",
            "run",
            str(manifest),
            "--profile",
            "source",
            "--output-dir",
            str(output),
        ])
        == 3
    )
    frame = assert_cli_schema(capsys.readouterr().out)
    assert frame["publications"] == {
        "batch-root": "committed",
        "batch-items": "unpublished",
        "batch-initial-summary": "committed",
        "batch-summary": "not-requested",
    }
    assert not (output / "one").exists()
    assert (output / "batch.json").is_file()
