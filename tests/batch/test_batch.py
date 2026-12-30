# SPDX-License-Identifier: AGPL-3.0-only
"""Batch continuation, strict inputs, confined publication and privacy."""

import errno
import importlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest
from filelock import FileLock

from odfa11y import api, publish
from odfa11y.batch import load_batch_file
from odfa11y.batch.batch_file import preflight
from odfa11y.batch.record import BatchItemResult, BatchRecord
from odfa11y.batch.summary import publish_summary
from odfa11y.budget import Budget
from odfa11y.cli import main
from odfa11y.errors import IoFailure, OutputOccupied, PlanError
from odfa11y.evidence import check_bundle
from odfa11y.progress import ProgressEvent, Step, StepState
from odfa11y.status import Profile
from tests.fixtures.native import native_fakes
from tests.fixtures.plans import plan_header
from tests.fixtures.records import batch_item
from tests.fixtures.runs import RunSettings, run_batch
from tests.fixtures.schema import assert_record_schema
from tests.fixtures.writer import make_minimal_odt


def write_batch_file(tmp_path: Path, entries: list[tuple[str, str, str]]) -> Path:
    """Create independently specified batch inputs.

    Returns
    -------
    Path
        The TOML manifest.

    """
    path = tmp_path / "batch.toml"
    path.write_text(
        'schema_version = 2\ncontract = "serial-journal-1"\n'
        + "\n".join(
            f'[[documents]]\nid = "{identity}"\nsource = "{source}"\nplan = "{plan}"\n'
            for identity, source, plan in entries
        )
    )
    return path


def test_batch_continues_after_bad_plan_missing_source_and_gate_failure(tmp_path: Path) -> None:
    make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(
        plan_header(tmp_path / "doc.odt")
        + '[decisions."document.metadata"]\ntitle = "Invented title"\nlanguage = "en"\n'
    )
    (tmp_path / "bad.toml").write_text("[misspelled]\nx = 1")
    (tmp_path / "broken.odt").write_bytes(b"invalid document")
    manifest = write_batch_file(
        tmp_path,
        [
            ("badplan", "doc.odt", "bad.toml"),
            ("missing", "missing.odt", "plan.toml"),
            ("broken", "broken.odt", "plan.toml"),
            ("valid", "doc.odt", "plan.toml"),
        ],
    )
    record = run_batch(manifest, tmp_path / "out", RunSettings(profile=Profile.parse("source")))
    assert_record_schema(record)
    assert record.status == "failed"
    assert record.outcome_kind == "execution-failure"
    assert [item.outcome_kind for item in record.items] == [
        "usage-error",
        "execution-failure",
        "errors",
        "passed",
    ]
    assert [item.status for item in record.items] == ["refused", "refused", "refused", "recorded"]
    assert record.items[-1].evidence == "valid"
    assert record.remaining_ids == ()
    summary = (tmp_path / "out" / "batch.json").read_text()
    assert str(tmp_path) not in summary
    assert "doc.odt" not in summary
    assert json.loads(summary)["pending_ids"] == []
    assert all(not (tmp_path / "out" / item.id).exists() for item in record.items[:-1])
    assert all(item.error is not None for item in record.items[:-1])
    assert check_bundle(tmp_path / "out" / "valid") == []


@pytest.mark.parametrize(
    "identity", ["../escape", "CON", "nul", "A.B", "space name", "x" * 65, "é", "batch.json"]
)
def test_unsafe_ids_rejected_without_output(tmp_path: Path, identity: str) -> None:
    manifest = write_batch_file(tmp_path, [(identity, "doc.odt", "plan.toml")])
    with pytest.raises(PlanError):
        run_batch(manifest, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_case_collision_is_global_preflight(tmp_path: Path) -> None:
    manifest = write_batch_file(tmp_path, [("Doc", "a", "p"), ("doc", "b", "q")])
    with pytest.raises(PlanError, match="unique"):
        run_batch(manifest, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "contents",
    [
        "",
        "documents = []",
        "documents = 4",
        '[[documents]]\nid="a"\nsource="a"\nplan="p"\nextra=true',
        '[[documents]]\nid="a"\nsource="/absolute"\nplan="p"',
        '[[documents]]\nid="a"\nsource="//host/share"\nplan="p"',
        '[[documents]]\nid="a"\nsource="C:relative"\nplan="p"',
        '[[documents]]\nid="a"\nsource="C:/absolute"\nplan="p"',
        '[[documents]]\nid="a"\nsource=1\nplan="p"',
    ],
)
def test_strict_manifest_rejects_wrong_shapes(tmp_path: Path, contents: str) -> None:
    manifest = tmp_path / "batch.toml"
    manifest.write_text(contents)
    with pytest.raises(PlanError):
        load_batch_file(manifest)


def test_occupied_output_and_hardlink_are_preserved(tmp_path: Path) -> None:
    manifest = write_batch_file(tmp_path, [("doc", "a", "p")])
    output = tmp_path / "out"
    os.link(manifest, output)
    before = manifest.read_bytes()
    with pytest.raises(OutputOccupied):
        run_batch(manifest, output)
    assert output.read_bytes() == manifest.read_bytes() == before


def test_symlink_output_and_ancestor_are_rejected(tmp_path: Path) -> None:
    manifest = write_batch_file(tmp_path, [("doc", "a", "p")])
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    for output in (alias, alias / "out"):
        with pytest.raises(OutputOccupied, match="symbolic"):
            run_batch(manifest, output)
    assert list(real.iterdir()) == []


def test_input_under_future_output_is_rejected_before_creation(tmp_path: Path) -> None:
    manifest = write_batch_file(tmp_path, [("doc", "out/document.odt", "p")])
    with pytest.raises(OutputOccupied, match="contain"):
        preflight(manifest, tmp_path / "out", load_batch_file(manifest))
    assert not (tmp_path / "out").exists()


def test_repeated_sources_and_hardlinked_plans_are_read_only(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(
        plan_header(tmp_path / "doc.odt")
        + '[decisions."document.metadata"]\ntitle = "T"\nlanguage = "en"'
    )
    os.link(plan, tmp_path / "alias.toml")
    before = source.read_bytes()
    manifest = write_batch_file(
        tmp_path, [("one", "doc.odt", "plan.toml"), ("two", "doc.odt", "alias.toml")]
    )
    record = run_batch(manifest, tmp_path / "out", RunSettings(profile=Profile.parse("source")))
    assert record.outcome_kind == "passed"
    assert source.read_bytes() == before
    assert plan.read_bytes() == (tmp_path / "alias.toml").read_bytes()


def test_execution_and_publication_failures_do_not_stop_later_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = importlib.import_module("odfa11y.application.run")
    original = runner.execute
    make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(
        plan_header(tmp_path / "doc.odt")
        + '[decisions."document.metadata"]\ntitle="T"\nlanguage="en"'
    )
    manifest = write_batch_file(
        tmp_path, [(name, "doc.odt", "plan.toml") for name in ("broken", "valid")]
    )

    def failing_pipeline(state, output_dir, **kwargs):
        if output_dir.parent.name == "broken.work":
            message = "PRIVATE /private/host/path"
            raise OSError(message)
        return original(state, output_dir, **kwargs)

    monkeypatch.setattr(runner, "execute", failing_pipeline)
    record = run_batch(manifest, tmp_path / "out", RunSettings(profile=Profile.parse("source")))
    assert [item.outcome_kind for item in record.items] == ["execution-failure", "passed"]
    assert record.items[0].failed_stage is None
    assert record.items[0].error is not None
    assert not (tmp_path / "out" / "broken").exists()
    assert "/private/host" not in (tmp_path / "out" / "batch.json").read_text()


def test_aggregate_precedence_and_atomic_summary_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = "a" * 64
    one = batch_item("one", 1)
    two = batch_item("two", 2)
    record = BatchRecord(
        profile=Profile.PRODUCTION,
        items=(one, BatchItemResult("two"), BatchItemResult("three")),
    )
    publish_summary(tmp_path, record.summary(identity))
    previous = (tmp_path / "batch.json").read_bytes()
    original = Path.replace

    def failed_replace(path: Path, destination: str | Path) -> Path:
        if str(destination).endswith("batch.json"):
            msg = "publication failed"
            raise OSError(msg)
        return original(path, destination)

    record = replace(record, items=(one, two, BatchItemResult("three")))
    assert record.outcome_kind == "errors"
    record = replace(record, items=(one, two, batch_item("three", 3)))
    assert record.outcome_kind == "execution-failure"
    monkeypatch.setattr(Path, "replace", failed_replace)
    with pytest.raises(IoFailure, match="publication"):
        publish_summary(tmp_path, record.summary(identity))
    assert (tmp_path / "batch.json").read_bytes() == previous
    assert [path.name for path in tmp_path.iterdir()] == ["batch.json"]


def test_preparation_failure_never_calls_bundle_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher = importlib.import_module("odfa11y.run.publication")
    original = publisher.write_bundle
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(
        tmp_path, [("failed", "doc.odt", "missing.toml"), ("valid", "doc.odt", "plan.toml")]
    )
    calls = []

    def publish(target, *args, **kwargs):
        calls.append(target.parent.name)
        return original(target, *args, **kwargs)

    monkeypatch.setattr(publisher, "write_bundle", publish)
    result = run_batch(manifest, tmp_path / "out", RunSettings(profile=Profile.SOURCE))
    assert calls == ["valid.work"]
    assert result.items[0].outcome_kind == "execution-failure"
    assert result.items[0].error is not None
    assert result.items[0].evidence is None
    assert not (tmp_path / "out" / "failed").exists()
    assert check_bundle(tmp_path / "out" / "valid") == []


def test_resume_reconciles_a_bundle_published_before_its_terminal_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    runner = importlib.import_module("odfa11y.batch.execute")
    original = runner.terminal

    def stop_after_bundle(path, *args):
        if path.name == "one.terminal.json":
            raise KeyboardInterrupt
        original(path, *args)

    with monkeypatch.context() as patch:
        patch.setattr(runner, "terminal", stop_after_bundle)
        stopped = api.batch(manifest, output, profile=Profile.SOURCE)
        assert stopped.failure is not None
        assert stopped.failure.code == "batch-interrupted"
    previous = (output / "one" / "manifest.json").read_bytes()
    assert not (output / ".journal" / "one.terminal.json").exists()
    monkeypatch.setattr(runner, "terminal", original)
    result = api.batch(manifest, output, profile=Profile.SOURCE, resume=True)
    assert result.status == "completed"
    assert (output / "one" / "manifest.json").read_bytes() == previous
    source.write_bytes(source.read_bytes() + b"changed")
    with pytest.raises(OutputOccupied, match="changed"):
        api.batch(manifest, output, profile=Profile.SOURCE, resume=True)


@pytest.mark.parametrize("resume", [False, True])
def test_batch_requires_an_exact_integer_schema_version(tmp_path: Path, resume: bool) -> None:
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    manifest.write_text(manifest.read_text().replace("schema_version = 2", "schema_version = 2.0"))
    output = tmp_path / "out"
    with pytest.raises(PlanError, match="Unsupported batch manifest"):
        api.batch(manifest, output, profile=Profile.SOURCE, resume=resume)
    assert not output.exists()


@pytest.mark.parametrize("limit", ["bytes", "admission-deadline", "deadline"])
def test_resume_budget_stop_projects_completed_terminal_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    final = api.batch(manifest, output, profile=Profile.SOURCE)
    original_manifest = (output / "one" / "manifest.json").read_bytes()
    terminal = output / ".journal" / "one.terminal.json"
    initial_terminal = terminal.read_bytes()
    initial_summary = (output / "batch.json").read_bytes()
    now = 0.0
    application = importlib.import_module("odfa11y.application.batch")
    monkeypatch.setattr(
        application, "Budget", lambda wall, size: Budget(wall, size, _clock=lambda: now)
    )
    if limit == "admission-deadline":
        execution = importlib.import_module("odfa11y.batch.execute")
        project = execution._project_remaining

        def finish_after_deadline(*args, **kwargs):
            nonlocal now
            observed = project(*args, **kwargs)
            now = 2.0
            return observed

        monkeypatch.setattr(execution, "_project_remaining", finish_after_deadline)

    def observe(event: ProgressEvent) -> None:
        nonlocal now
        if event.step == Step.BATCH_ITEM and event.state == StepState.RUNNING:
            now = 2.0

    result = api.batch(
        manifest,
        output,
        profile=Profile.SOURCE,
        resume=True,
        observer=observe,
        evidence_bytes=1 if limit != "deadline" else None,
        wall_time=1 if limit != "bytes" else None,
    )
    assert result.failure is not None
    assert result.failure.code == "budget-exceeded"
    assert result.publications["batch-summary"] == "not-requested"
    assert result.as_dict()["items"] == final.as_dict()["items"]
    assert result.remaining_ids == ()
    if limit == "bytes":
        assert result.recovery is not None
        assert result.recovery.action is api.RemedyAction.RESUME_BATCH
        assert result.recovery.detail is not None
        assert "evidence byte limit" in result.recovery.detail
    else:
        assert result.recovery is None
    assert (output / "batch.json").read_bytes() == initial_summary
    assert terminal.read_bytes() == initial_terminal
    assert (output / "one" / "manifest.json").read_bytes() == original_manifest


def test_native_resume_refuses_changed_provenance_and_restores_matching_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(
        tmp_path, [(item, "doc.odt", "plan.toml") for item in ("one", "two")]
    )
    output = tmp_path / "out"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    native = native_fakes()
    seen = []

    def export(source, destination, settings):
        seen.append(settings.office.locale.child_environment()["LANG"])
        return native.export(source, destination, settings)

    operations = replace(native, export=export)

    def stop_after_first(event: ProgressEvent) -> None:
        if (event.step, event.state, event.item) == (Step.BATCH_ITEM, StepState.RUNNING, "two"):
            raise KeyboardInterrupt

    stopped = api.batch(
        manifest,
        output,
        profile=Profile.PDF,
        native_tools=operations,
        observer=stop_after_first,
    )
    assert stopped.failure is not None
    assert stopped.failure.code == "batch-interrupted"
    saved = {path: path.read_bytes() for path in output.rglob("*") if path.is_file()}
    monkeypatch.setenv("LANG", "C")
    with pytest.raises(OutputOccupied, match="execution context changed"):
        api.batch(manifest, output, profile=Profile.PDF, native_tools=operations, resume=True)
    assert not (output / "two").exists()
    assert {path: path.read_bytes() for path in saved} == saved
    assert seen == ["en_US.UTF-8"] * 2
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    result = api.batch(manifest, output, profile=Profile.PDF, native_tools=operations, resume=True)
    assert result.status == "completed"
    assert seen == ["en_US.UTF-8"] * 4
    assert (output / "one/run.json").read_bytes() == saved[output / "one/run.json"]


def test_resume_refuses_retired_journal_contract(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    api.batch(manifest, output, profile=Profile.SOURCE)
    identity = output / ".journal/batch.json"
    shape = json.loads(identity.read_text())
    shape["contract"] = "native-context-journal-6"
    identity.write_text(json.dumps(shape))
    with pytest.raises(OutputOccupied, match="Unsupported batch journal contract"):
        api.batch(manifest, output, profile=Profile.SOURCE, resume=True)
    assert check_bundle(output / "one") == []


def test_only_one_concurrent_fresh_batch_can_create_its_root(tmp_path: Path, monkeypatch) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    synchronize = Barrier(2, timeout=10)
    module = importlib.import_module("odfa11y.batch.execute")
    original = module.publish_directory

    def race(staged, destination, *, exclusive=False):
        if destination == output:
            assert exclusive
            assert (staged / ".journal" / "batch.json").is_file()
            synchronize.wait()
        return original(staged, destination, exclusive=exclusive)

    def invoke() -> str:
        try:
            return api.batch(manifest, output, profile=Profile.SOURCE).status
        except OutputOccupied:
            return "occupied"

    monkeypatch.setattr(module, "publish_directory", race)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: invoke(), range(2))) == ["completed", "occupied"]
    assert check_bundle(output / "one") == []


def test_resume_fails_with_the_same_held_journal_lock(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    api.batch(manifest, output, profile=Profile.SOURCE)
    summary = (output / "batch.json").read_bytes()
    with FileLock(output / ".journal" / "owner.lock", timeout=0):
        child = subprocess.run(  # noqa: S603 Explicit interpreter and fixed command.
            [
                sys.executable,
                "-m",
                "odfa11y",
                "--json",
                "batch",
                "run",
                str(manifest),
                "--output-dir",
                str(output),
                "--profile",
                "source",
                "--resume",
            ],
            capture_output=True,
            check=False,
            timeout=30,
        )
    assert child.returncode == 4, child.stderr
    refusal = json.loads(child.stdout)
    assert refusal["failure"]["code"] == "output-occupied"
    assert "owns this batch" in refusal["failure"]["message"]
    assert (output / "batch.json").read_bytes() == summary
    assert check_bundle(output / "one") == []


def test_batch_preview_checks_source_and_shows_answers_without_output(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_native(_path: str | Path | None) -> str:
        pytest.fail("A batch preview must not locate a native tool.")

    monkeypatch.setenv("ODFA11Y_PROFILE", "invalid-execution-profile")
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(
        plan_header(source) + '[decisions."document.metadata"]\ntitle = "Reviewed batch title"\n'
    )
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    assert (
        main(
            ["--json", "batch", "preview", str(manifest)],
            native_tools=api.NativeTools(locate=unexpected_native),
        )
        == 0
    )
    preview = json.loads(capsys.readouterr().out)["payload"]
    assert "Reviewed batch title" in preview["items"][0]["delta"]["answer_diff"]
    assert preview["items"][0]["failure"] is None
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "batch.toml",
        "doc.odt",
        "plan.toml",
    ]


@pytest.mark.parametrize(
    "boundary",
    [
        "verify",
        "before-move",
        "after-move",
        "missing-receipt",
        "changed-receipt",
        "corruption",
        "inputs",
    ],
)
def test_resume_preserves_sealed_item_at_promotion_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    workspace = output / ".journal" / "one.work"
    staged = workspace / "bundle"
    final = output / "one"
    _interrupt_at_batch_promotion(manifest, output, staged, boundary, monkeypatch)

    evidence = final if boundary in {"after-move", "missing-receipt"} else staged
    receipt = workspace / "receipt.json"
    original = {file.name: file.read_bytes() for file in evidence.iterdir()}
    assert api.verify_evidence(evidence).completeness == "passed"
    assert receipt.exists() == (boundary != "verify")
    prepares = []

    def observe(event: ProgressEvent) -> None:
        if event.step is Step.PREPARE and event.state is StepState.RUNNING:
            prepares.append(event.item)

    if boundary == "missing-receipt":
        _refused_without_promotion_receipt(manifest, output, receipt, observe)
        assert {file.name: file.read_bytes() for file in evidence.iterdir()} == original
    if boundary == "changed-receipt":
        altered = evidence / "manifest.json"
        altered.write_bytes(original["manifest.json"] + b"\n")
        assert api.verify_evidence(evidence).completeness == "passed"
        refused = api.batch(manifest, output, profile=Profile.SOURCE, resume=True, observer=observe)
        assert refused.failure is not None
        assert "promotion receipt" in refused.failure.message
        assert refused.recovery is None
        assert altered.read_bytes() == original["manifest.json"] + b"\n"
        assert receipt.exists()
        assert not final.exists()
        altered.write_bytes(original["manifest.json"])
    if boundary == "corruption":
        altered = evidence / "run.json"
        altered.write_bytes(b"corrupt")
        refused = api.batch(manifest, output, profile=Profile.SOURCE, resume=True, observer=observe)
        assert refused.failure is not None
        assert "intact published evidence" in refused.failure.message
        assert refused.recovery is None
        assert altered.read_bytes() == b"corrupt"
        assert receipt.exists()
        altered.write_bytes(original["run.json"])
    if boundary == "inputs":
        old_source = source.read_bytes()
        source.write_bytes(old_source + b"changed")
        with pytest.raises(OutputOccupied, match="context changed"):
            api.batch(manifest, output, profile=Profile.SOURCE, resume=True, observer=observe)
        assert {file.name: file.read_bytes() for file in evidence.iterdir()} == original
        source.write_bytes(old_source)
    resumed = api.batch(manifest, output, profile=Profile.SOURCE, resume=True, observer=observe)
    assert resumed.items[0].status == "recorded"
    assert prepares == []
    assert not workspace.exists()
    assert {file.name: file.read_bytes() for file in final.iterdir()} == original


def _interrupt_at_batch_promotion(manifest, output, staged, boundary, monkeypatch) -> None:
    runner = importlib.import_module("odfa11y.batch.execute")
    publish = runner.publish_directory
    verify = runner._verified
    interrupted = False

    def stop_at_promotion(source, destination, *, exclusive=False):
        if destination == output:
            return publish(source, destination, exclusive=exclusive)
        if boundary in {"after-move", "missing-receipt"}:
            publish(source, destination, exclusive=exclusive)
        raise KeyboardInterrupt

    def stop_during_verification(path, item, binding):
        nonlocal interrupted
        assert path == staged
        if not interrupted:
            interrupted = True
            raise KeyboardInterrupt
        return verify(path, item, binding)

    with monkeypatch.context() as patch:
        if boundary == "verify":
            patch.setattr(runner, "_verified", stop_during_verification)
        else:
            patch.setattr(runner, "publish_directory", stop_at_promotion)
        stopped = api.batch(manifest, output, profile=Profile.SOURCE)
        assert stopped.failure is not None
        assert stopped.failure.code == "batch-interrupted"


def _refused_without_promotion_receipt(manifest, output, receipt, observer) -> None:
    receipt_bytes = receipt.read_bytes()
    receipt.unlink()
    refused = api.batch(manifest, output, profile=Profile.SOURCE, resume=True, observer=observer)
    assert refused.failure is not None
    assert "missing its promotion receipt" in refused.failure.message
    assert refused.recovery is None
    receipt.write_bytes(receipt_bytes)


def test_failed_gate_remains_a_recorded_run(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt", title="")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    result = api.batch(manifest, output, profile=api.Profile.SOURCE)
    item = result.items[0]
    assert item.status == "recorded"
    assert item.evidence == "one"
    assert item.failed_stage is api.Stage.AUDIT_REMEDIATED
    assert item.outcome_kind is api.OutcomeKind.ERRORS
    assert result.remaining_ids == ()
    assert check_bundle(output / "one") == []


def test_promotion_sync_failure_projects_item_and_resumes_without_charging_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    evidence = output / "one"
    triggered = False
    original = publish._sync_directory

    def stop_after_promotion(path: Path) -> None:
        nonlocal triggered
        if not triggered and path == output and evidence.is_dir():
            triggered = True
            raise OSError(errno.EIO, f"Batch promotion sync fault at {output}/private/canary.")
        original(path)

    monkeypatch.setattr(publish, "_sync_directory", stop_after_promotion)
    stopped = api.batch(manifest, output, profile=Profile.SOURCE)
    assert stopped.failure is not None
    assert stopped.failure.code == "publication-sync-failed"
    assert str(output) not in stopped.failure.message
    assert str(output) not in (output / "batch.json").read_text()
    assert stopped.items[0].status == "recorded"
    assert stopped.items[0].evidence == "one"
    assert stopped.remaining_ids == ()
    assert stopped.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert check_bundle(evidence) == []
    previous = {path: path.read_bytes() for path in evidence.rglob("*") if path.is_file()}
    retained_bytes = sum(map(len, previous.values()))
    observed = []

    resumed = api.batch(
        manifest,
        output,
        profile=Profile.SOURCE,
        resume=True,
        observer=observed.append,
        evidence_bytes=retained_bytes,
    )
    assert resumed.outcome_kind is api.OutcomeKind.PASSED
    assert not any(event.step == api.Step.PREPARE for event in observed)
    assert {path: path.read_bytes() for path in previous} == previous


def test_summary_write_failure_does_not_replace_previous_snapshot_or_hide_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    output = tmp_path / "out"
    summary = output / "batch.json"
    original = Path.replace
    initial = None

    def stop_final_update(path: Path, destination: Path) -> Path:
        nonlocal initial
        if destination == summary and (output / "one").is_dir():
            initial = summary.read_bytes()
            raise PermissionError(errno.EACCES, f"Summary update permission fault at {summary}.")
        return original(path, destination)

    monkeypatch.setattr(Path, "replace", stop_final_update)
    result = api.batch(manifest, output, profile=Profile.SOURCE)
    assert result.summary_failure is not None
    assert result.summary_failure.code == "io-failure"
    assert str(output) not in result.summary_failure.message
    assert result.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert result.items[0].status == "recorded"
    assert check_bundle(output / "one") == []
    assert summary.read_bytes() == initial
    assert json.loads(summary.read_bytes())["items"][0]["status"] == "pending"


@pytest.mark.parametrize(
    ("action", "expected_remedy"),
    [
        (
            api.RemedyAction.INSTALL_TOOL,
            {"action": "install-tool", "target": "LibreOffice", "detail": None},
        ),
        (api.RemedyAction.CHOOSE_BATCH_ROOT, None),
    ],
)
def test_retained_batch_failure_uses_portable_recovery_vocabulary(
    tmp_path: Path, action: api.RemedyAction, expected_remedy: dict[str, str | None] | None
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source), encoding="utf-8")
    manifest = write_batch_file(tmp_path, [("one", "source.odt", "plan.toml")])
    output = tmp_path / "evidence"

    def refuse(_requested: str | Path | None) -> str:
        message = "Controlled office selection failure."
        raise api.ToolFailure(message, remedy=api.Remedy(action, "LibreOffice"))

    native = replace(native_fakes(), locate=refuse)
    result = api.batch(manifest, output, native_tools=native)
    assert result.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    journal = output / ".journal" / "one.terminal.json"
    summary = output / "batch.json"
    journal_before, summary_before = journal.read_bytes(), summary.read_bytes()
    terminal = json.loads(journal_before)
    assert terminal["schema_version"] == 1
    assert terminal["outcome"] == {
        "code": "tool-failed",
        "message": "Controlled office selection failure.",
        "outcome_kind": "execution-failure",
        "problems": [],
        "details": "",
        "remedy": expected_remedy,
    }
    assert json.loads(summary_before)["schema_version"] == 4
    assert json.loads(summary_before)["items"][0]["error"] == terminal["outcome"]
    assert_record_schema(result)

    resumed = api.batch(manifest, output, native_tools=native, resume=True)
    assert resumed == result
    assert result.publications["batch-initial-summary"] == "committed"
    assert resumed.publications["batch-initial-summary"] == "not-requested"
    assert journal.read_bytes() == journal_before
    assert summary.read_bytes() == summary_before
