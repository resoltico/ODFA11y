# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise SARIF through CLI dispatch and real document/PDF boundaries."""

import importlib
import json
import os
from dataclasses import replace
lazy from pathlib import Path

import pytest
from jsonschema import Draft7Validator

from odfa11y import publish
from odfa11y.application.native import NativeTools
from odfa11y.cli import main, transport
from odfa11y.errors import ToolFailure
from odfa11y.rules import registry as rules
from tests.fixtures.native import native_fakes, validation_result
from tests.fixtures.pdf import tagged_writer, text_pdf
from tests.fixtures.schema import assert_cli_schema
from tests.fixtures.writer import make_minimal_odt
from tests.report.test_sarif import SCHEMA
lazy from odfa11y.native.libreoffice import ExportSettings


def _run_log(output: str) -> dict:
    payload = json.loads(output)
    Draft7Validator(
        json.loads(SCHEMA.read_bytes()), format_checker=Draft7Validator.FORMAT_CHECKER
    ).validate(payload)
    return payload["runs"][0]


def test_audit_sarif_mixes_odf_pdf_and_validation_reports_without_local_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    odf = make_minimal_odt(tmp_path / "document.odt", features={"with_image_without_alt": True})
    pdf = tmp_path / "tagged.pdf"
    tagged_writer().write(pdf)
    arguments = [
        "audit",
        str(odf),
        str(pdf),
        "--sarif",
        "-",
        "--source-root",
        str(tmp_path),
        "--pdf-target",
        "ua1",
        "--verapdf",
        str(tmp_path / "missing-validator"),
    ]
    assert (
        main(
            arguments,
            native_tools=replace(
                native_fakes(), validate=lambda pdf, **_kwargs: validation_result(Path(pdf), False)
            ),
        )
        == 2
    )
    output = capsys.readouterr()
    assert not output.err
    assert str(tmp_path) not in output.out
    assert "missing-validator" not in output.out
    run = _run_log(output.out)
    assert run["artifacts"] == [
        {"location": {"uri": "document.odt"}},
        {"location": {"uri": "tagged.pdf"}},
    ]
    by_rule = {result["ruleId"]: result for result in run["results"]}
    assert (
        by_rule[rules.GRAPHIC001.id]["locations"][0]["physicalLocation"]["artifactLocation"][
            "index"
        ]
        == 0
    )
    assert (
        by_rule[rules.PDFUA001.id]["locations"][0]["physicalLocation"]["artifactLocation"]["index"]
        == 1
    )
    assert by_rule[rules.PDFUA001.id]["level"] == "error"


def test_compare_odf_sarif_refers_to_original_inputs_after_temporary_pdfs_are_deleted(
    native_tools: NativeTools,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    candidate = make_minimal_odt(tmp_path / "candidate.odt")
    generated: list[Path] = []

    def exporter(input_path: Path, destination: Path, _settings: ExportSettings) -> Path:
        assert input_path not in {source, candidate}
        assert input_path.name in {source.name, candidate.name}
        generated.append(destination)
        line = "Unchanged" if input_path.name == source.name else "Changed"
        return text_pdf(destination, [[line]])

    native_tools = replace(native_tools, export=exporter)
    assert (
        main(
            [
                "compare",
                str(source),
                str(candidate),
                "--sarif",
                "-",
                "--source-root",
                str(tmp_path),
            ],
            native_tools=native_tools,
        )
        == 2
    )
    output = capsys.readouterr()
    assert not output.err
    assert generated
    assert all(not path.exists() for path in generated)
    assert "odfa11y-compare-" not in output.out
    run = _run_log(output.out)
    assert run["artifacts"] == [
        {"location": {"uri": "candidate.odt"}},
        {"location": {"uri": "source.odt"}},
    ]
    finding = next(result for result in run["results"] if result["ruleId"] == rules.FIDELITY003.id)
    assert [
        loc["physicalLocation"]["artifactLocation"]["index"] for loc in finding["locations"]
    ] == [0, 1]
    assert "Changed" not in output.out


def test_compare_real_pdfs_has_candidate_then_source_artifact_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = text_pdf(tmp_path / "source.pdf", [["Source sentence"]])
    candidate = text_pdf(tmp_path / "candidate.pdf", [["Candidate sentence"]])
    assert (
        main([
            "compare",
            str(source),
            str(candidate),
            "--sarif",
            "-",
            "--source-root",
            str(tmp_path),
        ])
        == 2
    )
    run = _run_log(capsys.readouterr().out)
    assert run["artifacts"][0]["location"]["uri"] == "candidate.pdf"
    assert run["artifacts"][1]["location"]["uri"] == "source.pdf"
    assert any(result["ruleId"] == rules.FIDELITY003.id for result in run["results"])


@pytest.mark.parametrize("suffix", ["odt", "pdf"])
def test_malformed_existing_inputs_still_produce_valid_private_sarif(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], suffix: str
) -> None:
    source = tmp_path / f"malformed.{suffix}"
    source.write_bytes(b"%PDF-invalid" if suffix == "pdf" else b"PK\x03\x04invalid ZIP document")
    assert (
        main([
            "audit",
            str(source),
            "--sarif",
            "-",
            "--source-root",
            str(tmp_path),
        ])
        == 2
    )
    output = capsys.readouterr()
    run = _run_log(output.out)
    assert run["results"]
    assert str(tmp_path) not in output.out
    assert {item["ruleId"] for item in run["results"]} <= {
        rules.PDF001.id,
        rules.PKG001.id,
    }


def test_missing_explicit_root_and_outside_sources_fail_without_emitting_partial_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    root = tmp_path / "confined"
    root.mkdir()
    for extra in ([], ["--source-root", str(root)]):
        assert main(["audit", str(source), "--sarif", "-", *extra]) == 4
        output = capsys.readouterr()
        if extra:
            log = _run_log(output.out)
            assert not log["results"]
            assert log["invocations"][0]["exitCode"] == 4
            assert not log["invocations"][0]["executionSuccessful"]
            assert not output.err
        else:
            assert not output.out
            assert "Select --source-root together with --sarif" in output.err


def test_missing_source_fails_without_fake_findings_or_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main([
            "audit",
            str(tmp_path / "missing.odt"),
            "--sarif",
            "-",
            "--source-root",
            str(tmp_path),
        ])
        == 3
    )
    output = capsys.readouterr()
    log = _run_log(output.out)
    assert not log["results"]
    assert log["invocations"][0]["exitCode"] == 3
    assert not output.err
    assert "Traceback" not in output.out
    assert str(tmp_path) not in output.err


@pytest.mark.parametrize(
    "arguments",
    [
        ["remediate", "publish", "source", "--output", "destination", "--plan", "plan"],
        ["run", "source", "--plan", "plan", "--output-dir", "output"],
        ["batch", "run", "manifest", "--output-dir", "output"],
        ["styles", "source"],
        ["doctor"],
    ],
)
def test_nonreport_commands_reject_sarif_instead_of_printing_other_format(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([*arguments, "--sarif", "-"]) == 4
    captured = capsys.readouterr()
    assert not captured.out
    assert (
        "unrecognized arguments: --sarif" in captured.err
        or "invalid choice: 'styles'" in captured.err
    )


def test_sarif_preserves_strict_warning_exit_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_minimal_odt(tmp_path / "warnings.odt", features={"with_plain_email": True})
    arguments = ["audit", str(source), "--sarif", "-", "--source-root", str(tmp_path)]
    assert main(arguments) == 0
    baseline = _run_log(capsys.readouterr().out)
    assert main([*arguments, "--strict"]) == 1
    strict = _run_log(capsys.readouterr().out)
    assert strict["results"] == baseline["results"]
    assert strict["invocations"] == [{"executionSuccessful": True, "exitCode": 1}]
    assert baseline["invocations"] == [{"executionSuccessful": True, "exitCode": 0}]


@pytest.mark.parametrize("outside", [False, True])
def test_invalid_sarif_root_is_rejected_before_export_or_diff_output(
    native_tools: NativeTools,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    outside: bool,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    candidate = make_minimal_odt(tmp_path / "candidate.odt")
    calls: list[Path] = []

    def exporter(input_path: Path, destination: Path, _settings: ExportSettings) -> Path:
        calls.append(input_path)
        return text_pdf(destination, [["Actual comparison"]])

    native_tools = replace(native_tools, export=exporter)
    diff = tmp_path / "diff"
    extra: list[str] = []
    if outside:
        root = tmp_path / "confined"
        root.mkdir()
        extra = ["--source-root", str(root)]
    assert (
        main(
            [
                "compare",
                str(source),
                str(candidate),
                "--sarif",
                "-",
                "--diff-dir",
                str(diff),
                *extra,
            ],
            native_tools=native_tools,
        )
        == 4
    )
    assert not calls
    assert not diff.exists()
    output = capsys.readouterr()
    if outside:
        assert _run_log(output.out)["invocations"][0]["exitCode"] == 4
    else:
        assert not output.out
        assert "Select --source-root" in output.err


def test_sarif_tool_failure_omits_private_diagnostics_and_details_requires_human_opt_in(
    native_tools: NativeTools,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    candidate = make_minimal_odt(tmp_path / "candidate.odt")
    monkeypatch.setenv("COLUMNS", "240")
    diagnostic = f"{tmp_path}/private credentials=unpublishable"

    def exporter(_input: Path, _destination: Path, _settings: ExportSettings) -> Path:
        message = "Conversion failed"
        raise ToolFailure(message, details=diagnostic)

    native_tools = replace(native_tools, export=exporter)
    arguments = ["compare", str(source), str(candidate)]
    assert (
        main(
            [*arguments, "--sarif", "-", "--source-root", str(tmp_path)],
            native_tools=native_tools,
        )
        == 3
    )
    sarif_output = capsys.readouterr()
    log = _run_log(sarif_output.out)
    assert log["invocations"][0]["exitCode"] == 3
    assert "unpublishable" not in sarif_output.out
    assert "unpublishable" not in sarif_output.err
    assert str(tmp_path) not in sarif_output.err
    assert main(arguments, native_tools=native_tools) == 3
    assert "unpublishable" not in capsys.readouterr().err
    assert main([*arguments, "--details"], native_tools=native_tools) == 3
    assert diagnostic in capsys.readouterr().err


def test_named_sarif_is_a_receipt_and_keeps_findings_on_a_gate_failure(tmp_path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "warnings.odt", features={"with_plain_email": True})
    report = tmp_path / "report.sarif"
    args = [
        "--json",
        "audit",
        str(source),
        "--source-root",
        str(tmp_path),
        "--sarif",
        str(report),
        "--strict",
    ]
    assert main(args) == 1
    response = assert_cli_schema(capsys.readouterr().out)
    payload = response["payload"]
    assert payload["representation"]["output"]["state"] == "published"
    assert payload["representation"]["failure"] is None
    assert payload["inspection_outcome"] == "strict-warnings"
    original = report.read_bytes()
    assert _run_log(original.decode("utf-8"))["results"]

    assert main(args) == 4
    response = assert_cli_schema(capsys.readouterr().out)
    assert response["kind"] == "invocation-error"
    assert response["failure"]["code"] == "output-occupied"
    assert response["failure"]["remedy"]["action"] == "replace-regular-file"
    assert report.read_bytes() == original


def test_sarif_write_failure_keeps_available_audit_result(tmp_path, capsys, monkeypatch) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    report = tmp_path / "report.sarif"

    def denied(*_args, **_kwargs):
        message = "Synthetic output permission failure"
        raise PermissionError(message)

    monkeypatch.setattr(publish, "_commit_file", denied)
    assert (
        main([
            "--json",
            "audit",
            str(source),
            "--source-root",
            str(tmp_path),
            "--sarif",
            str(report),
        ])
        == 3
    )
    captured = capsys.readouterr()
    response = assert_cli_schema(captured.out)
    assert response["payload"]["inputs"][0]["source_name"] == source.name
    assert response["payload"]["representation"]["output"]["state"] == "failed"
    assert response["payload"]["inspection_outcome"] == "passed"
    assert response["outcome_kind"] == "execution-failure"
    assert not captured.err
    assert not report.exists()


def test_partial_raw_sarif_contains_only_aggregate_failure(tmp_path, capsys) -> None:
    good = make_minimal_odt(tmp_path / "warnings.odt", features={"with_plain_email": True})
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"Unsupported synthetic source")
    assert (
        main([
            "audit",
            str(good),
            str(bad),
            "--strict",
            "--sarif",
            "-",
            "--source-root",
            str(tmp_path),
        ])
        == 2
    )
    captured = capsys.readouterr()
    run = _run_log(captured.out)
    assert run["results"] == []
    assert run["invocations"][0]["exitCode"] == 2
    assert not captured.err


def test_named_sarif_view_options_change_display_without_changing_report(tmp_path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    baseline, filtered = (tmp_path / f"{name}.sarif" for name in ("baseline", "filtered"))
    args = ["audit", str(source), "--source-root", str(tmp_path), "--sarif"]
    assert main([*args, str(baseline)]) == 2
    captured = capsys.readouterr()
    assert "META001" in captured.out
    assert "Audit found errors" in captured.out
    assert "Wrote SARIF report" in captured.out
    assert not captured.err
    assert main([*args, str(filtered), "--width", "35", "--limit", "0"]) == 2
    captured = capsys.readouterr()
    assert "Showing 0 of" in captured.out
    assert "META001" not in captured.out
    assert max(map(len, captured.out.splitlines())) <= 35
    assert baseline.read_bytes() == filtered.read_bytes()
    assert main([*args, "-", "--width", "35"]) == 4
    captured = capsys.readouterr()
    assert not captured.out
    assert "require human text" in " ".join(captured.err.split())


def test_named_missing_source_has_own_failure_and_diagnostic_only_publication(
    tmp_path, capsys
) -> None:
    source = tmp_path / "missing.odt"
    output = tmp_path / "missing.sarif"
    args = ["audit", str(source), "--source-root", str(tmp_path), "--sarif", str(output)]
    assert main(args) == 3
    captured = capsys.readouterr()
    assert "could not complete" in captured.out
    assert "Wrote SARIF report" in captured.out
    assert "missing.odt" in captured.err
    run = _run_log(output.read_text(encoding="utf-8"))
    assert not run["results"]
    assert run["invocations"][0]["exitCode"] == 3
    assert not run["invocations"][0]["executionSuccessful"]


def _raw_comparison_args(directory: Path) -> list[str]:
    source = text_pdf(directory / "source.pdf", [["Original text"]])
    candidate = text_pdf(directory / "candidate.pdf", [["Changed text"]])
    return ["compare", str(source), str(candidate), "--sarif", "-", "--source-root", str(directory)]


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory modes do not deny Windows writes")
def test_raw_sarif_preserves_bytes_and_reports_real_difference_permission_failure(
    tmp_path, capsys, monkeypatch
) -> None:
    arguments = _raw_comparison_args(tmp_path)
    assert main(arguments) == 2
    baseline = capsys.readouterr()
    assert not baseline.err
    (invocation,) = _run_log(baseline.out)["invocations"]
    assert invocation == {"executionSuccessful": True, "exitCode": 2}

    locked = tmp_path / "read-only"
    locked.mkdir(mode=0o500)
    try:
        witness = locked / "permission-witness"
        try:
            witness.touch(exist_ok=False)
        except PermissionError:
            pass
        else:
            pytest.skip("This process can write to a read-only directory")
        destination = locked / "differences"
        assert main([*arguments, "--diff-dir", str(destination)]) == 3
        observed = capsys.readouterr()
        assert observed.out == baseline.out
        assert "Difference images: PermissionError" in observed.err
        assert "Choose an absent or empty output directory" in observed.err
        assert "Progress:" not in observed.err
        assert not destination.exists()

        def reject_layout(*_args, **_kwargs):
            message = "Controlled diagnostic layout failure"
            raise ValueError(message)

        with monkeypatch.context() as fault:
            fault.setattr(transport, "display_text", reject_layout)
            assert main([*arguments, "--diff-dir", str(destination)]) == 3
        fallback = capsys.readouterr()
        assert fallback.out == baseline.out
        assert "Difference images: PermissionError" in fallback.err
        assert "Choose an absent or empty output directory" in fallback.err
        assert not destination.exists()

        def interrupt_layout(*_args, **_kwargs):
            raise KeyboardInterrupt

        with monkeypatch.context() as fault:
            fault.setattr(transport, "display_text", interrupt_layout)
            assert main([*arguments, "--diff-dir", str(destination)]) == 3
        interrupted = capsys.readouterr()
        assert not interrupted.out
        assert "Response preparation interrupted." in interrupted.err
    finally:
        locked.chmod(0o700)


def test_raw_sarif_reports_post_commit_difference_failure_without_disclosing_paths(
    tmp_path, capsys, monkeypatch
) -> None:
    arguments = _raw_comparison_args(tmp_path)
    destination = tmp_path / "differences"
    comparison = importlib.import_module("odfa11y.application.compare")
    original = comparison.publish_directory

    def commit_then_fail(staged, output, **options):
        original(staged, output, **options)
        message = "Controlled sync failure for https://user:secret@example.test/"
        raise publish.PublicationSyncFailure(output, OSError(message))

    monkeypatch.setattr(comparison, "publish_directory", commit_then_fail)
    assert main([*arguments, "--diff-dir", str(destination)]) == 3
    observed = capsys.readouterr()
    (invocation,) = _run_log(observed.out)["invocations"]
    assert invocation == {"executionSuccessful": True, "exitCode": 2}
    assert "Controlled sync failure" in observed.err
    assert "Verify the committed output before retrying." in observed.err
    assert "user:secret" not in observed.out + observed.err
    assert str(tmp_path) not in observed.out + observed.err
    assert list(destination.glob("*.png"))
