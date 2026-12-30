# SPDX-License-Identifier: AGPL-3.0-only
"""Every command publishes its use case contract, independent of input cardinality."""

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from odfa11y import api
from odfa11y.cli import commands, main, transport
from odfa11y.cli.exit_codes import command_exit
from odfa11y.cli.parser import command_scopes
from odfa11y.rules import registry as rules
from tests.batch.test_batch import write_batch_file
from tests.fixtures.documents import Variant, make_flat, make_package
from tests.fixtures.native import native_fakes
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import assert_cli_schema, assert_record_schema, cli_payload
from tests.fixtures.writer import make_minimal_odt

COMMANDS = (
    "audit",
    "plan",
    "remediate",
    "export",
    "compare",
    "run",
    "batch",
    "evidence",
    "doctor",
)


@pytest.fixture
def forbid_human_renderers(monkeypatch) -> None:
    def forbidden(*_args, **_kwargs):
        pytest.fail("A human formatter was called for a machine response.")

    for renderer in (
        "_render_findings",
        "_render_verification",
        "_render_export",
        "render_remediation",
        "render_doctor",
        "render_run",
        "render_batch",
        "_receipt_text",
    ):
        monkeypatch.setattr(commands, renderer, forbidden)
    monkeypatch.setattr(transport, "display_text", forbidden)


@pytest.mark.parametrize("command", COMMANDS)
def test_json_is_exactly_the_result_contract(
    tmp_path: Path, capsys, command: str, forbid_human_renderers
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source))
    original = source.read_bytes()
    native = native_fakes()
    api_dir, cli_dir = tmp_path / "api", tmp_path / "cli"
    api_dir.mkdir()
    cli_dir.mkdir()
    match command:
        case "audit":
            result = api.audit(source, native_tools=native)
            arguments = [command, str(source)]
        case "plan":
            result = api.plan(source, output=api.FileTarget(api_dir / "plan.toml"))
            arguments = [command, "create", str(source), "--output", str(cli_dir / "plan.toml")]
        case "remediate":
            result = api.preview_remediation(source, plan)
            arguments = [command, "preview", str(source), "--plan", str(plan)]
        case "export":
            result = api.export(source, api_dir / "publication.pdf", native_tools=native)
            arguments = [command, str(source), str(cli_dir / "publication.pdf")]
        case "compare":
            result = api.compare(source, source, native_tools=native)
            arguments = [command, str(source), str(source)]
        case "run":
            result = api.run(source, plan, api_dir / "evidence", profile=api.Profile.SOURCE)
            arguments = [
                command,
                str(source),
                "--plan",
                str(plan),
                "--output-dir",
                str(cli_dir / "evidence"),
                "--profile",
                "source",
            ]
        case "batch":
            batch_file = write_batch_file(tmp_path, [("one", "source.odt", "plan.toml")])
            result = api.batch(batch_file, api_dir / "evidence", profile=api.Profile.SOURCE)
            arguments = [
                command,
                "run",
                str(batch_file),
                "--output-dir",
                str(cli_dir / "evidence"),
                "--profile",
                "source",
            ]
        case "evidence":
            directory = api_dir / "evidence"
            api.run(source, plan, directory, profile=api.Profile.SOURCE)
            result = api.verify_evidence(directory)
            arguments = [command, "verify", str(directory)]
        case "doctor":
            result = api.doctor(native_tools=native)
            arguments = [command]
    expected = assert_record_schema(result)
    assert expected.pop("outcome_kind") == result.outcome_kind

    assert main(["--json", *arguments], native_tools=native) == command_exit(result.outcome_kind)
    captured = capsys.readouterr()
    envelope = assert_cli_schema(captured.out)
    assert envelope["outcome_kind"] == result.outcome_kind
    _assert_projection(command, envelope["payload"], expected, cli_dir)
    assert not captured.err
    assert source.read_bytes() == original


def _assert_projection(command, payload, expected, cli_dir) -> None:
    match command:
        case "plan":
            receipt = payload["representation"]["output"]
            assert receipt["destination"] == str(cli_dir / "plan.toml")
            assert receipt["state"] == "published"
            expected["representation"]["output"]["destination"] = receipt["destination"]
            assert payload == expected
        case "run":
            assert payload["record"] == expected
            assert payload["evidence_directory"] == str(cli_dir / "evidence")
        case _:
            assert payload == expected


def test_config_show_publishes_the_selected_scope_and_effective_settings(capsys) -> None:
    assert main(["--json", "config", "show", "--profile", "source"]) == 0
    captured = capsys.readouterr()
    envelope = assert_cli_schema(captured.out)
    assert envelope["command"] == "config show"
    assert envelope["payload"]["profile"] == "source"
    assert envelope["payload"]["origins"]["profile"] == "command-line"
    assert not captured.err


@pytest.mark.parametrize("count", [1, 2])
def test_audit_cardinality_does_not_change_the_json_envelope(
    tmp_path: Path, capsys, count: int
) -> None:
    paths = [make_minimal_odt(tmp_path / f"source-{index}.odt") for index in range(count)]
    expected = assert_record_schema(api.audit(paths))
    assert expected.pop("outcome_kind") == "passed"
    assert main(["--json", "audit", *(str(path) for path in paths)]) == 0
    assert cli_payload(capsys.readouterr().out) == expected


@pytest.mark.parametrize("command", ["pipeline", "verify", "verify-evidence"])
def test_retired_commands_are_refused_without_work(tmp_path: Path, capsys, command: str) -> None:
    assert main([command, str(tmp_path / "missing")]) == 4
    assert not list(tmp_path.iterdir())
    assert not capsys.readouterr().out


def test_every_declared_argument_has_help() -> None:
    for parser in command_scopes():
        for action in parser.arguments:
            assert action.help


@pytest.mark.parametrize("command", COMMANDS)
def test_unknown_output_format_is_a_usage_error(command: str, tmp_path: Path) -> None:
    required = {
        "audit": ["source.odt"],
        "plan": ["create", "source.odt", "--output", str(tmp_path / "p.toml")],
        "remediate": ["publish", "source.odt", "--output", "out.odt", "--plan", "plan.toml"],
        "export": ["source.odt", "out.pdf"],
        "compare": ["a.pdf", "b.pdf"],
        "run": ["source.odt", "--plan", "plan.toml", "--output-dir", str(tmp_path / "out")],
        "batch": ["run", "batch.toml", "--output-dir", str(tmp_path / "out")],
        "evidence": ["verify", "evidence"],
        "doctor": [],
    }
    assert main([command, *required[command], "--format", "yaml"]) == 4
    assert not list(tmp_path.iterdir())


def test_text_foregrounds_the_gate_and_keeps_detailed_observations(tmp_path: Path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "warning.odt", features={"with_plain_email": True})
    assert main(["audit", str(source), "--strict", "--details"]) == 1
    text = capsys.readouterr().out
    assert text.count("Findings:") == 1
    assert text.count("Strict audit found warnings") == 1
    assert (
        text.index("Strict audit found warnings")
        < text.index("Findings:")
        < text.index("Open decisions:")
        < text.index("Facts:")
    )
    assert "Strict audit found warnings (exit 1)" in text


def test_sarif_failure_keeps_the_specific_reason_without_private_diagnostics(
    tmp_path: Path, capsys
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")

    def fail(*args, **kwargs):
        message = r"Conversion refused for C:\Users\private-person\document.odt and https://user:secret@example.test/"
        raise api.ToolFailure(message, details="PRIVATE raw diagnostic payload")

    native = replace(native_fakes(), export=fail)
    assert (
        main(
            [
                "compare",
                str(source),
                str(source),
                "--sarif",
                "-",
                "--source-root",
                str(tmp_path),
            ],
            native_tools=native,
        )
        == 3
    )
    output = capsys.readouterr()
    payload = json.loads(output.out)
    (invocation,) = payload["runs"][0]["invocations"]
    assert invocation["exitCode"] == 3
    assert invocation["executionSuccessful"] is False
    assert "private-person" not in output.out
    assert "user:secret" not in output.out
    assert "Conversion refused" in output.out
    assert "PRIVATE" not in output.out
    assert not output.err


def test_facade_exposes_no_retired_presentation_or_publication_helpers() -> None:
    for name in (
        "terminal_text",
        "render_reports",
        "FORMATS",
        "plan_blockers",
        "failure_status",
        "validate_timeout",
        "DEFAULT_TIMEOUT_SECONDS",
        "run_batch",
        "AuditRun",
        "render_json",
        "render_sarif",
        "check_report_destination",
        "publish_output",
    ):
        assert not hasattr(api, name), name


def test_batch_invalid_profile_is_refused_before_creating_output(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    batch_file = write_batch_file(tmp_path, [("one", source.name, "plan.toml")])
    with pytest.raises(api.InvalidOption):
        api.batch(batch_file, tmp_path / "output", profile=cast(api.Profile, "unknown"))
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("author", [make_flat, make_package], ids=["flat", "package"])
def test_unknown_odf_media_type_retains_public_package_diagnostics(
    tmp_path, capsys, author
) -> None:
    source = author(
        tmp_path, "text", Variant(media_type="application/vnd.oasis.opendocument.unknown")
    )
    original = source.read_bytes()
    result = api.audit(source)
    assert len(result.reports) == 1
    assert not result.failures
    assert not result.inputs[0].plannable
    assert rules.ODF006.id in {finding.rule_id for finding in result.reports[0].findings}
    assert result.reports[0].facts
    assert result.outcome_kind == "errors"
    expected = assert_record_schema(result)
    assert expected.pop("outcome_kind") == "errors"
    assert main(["--json", "audit", str(source)]) == 2
    assert cli_payload(capsys.readouterr().out) == expected
    assert source.read_bytes() == original


@pytest.mark.parametrize("content", [b"Unrelated text", b"<root/>"])
def test_unrelated_input_remains_a_public_input_failure(tmp_path, capsys, content) -> None:
    source = tmp_path / "input.bin"
    source.write_bytes(content)
    result = api.audit(source)
    assert not result.reports
    assert isinstance(result.inputs[0].error, api.DocumentRefusal)
    assert main(["--json", "audit", str(source)]) == 2
    expected = assert_record_schema(result)
    assert expected.pop("outcome_kind") == "errors"
    assert cli_payload(capsys.readouterr().out) == expected


def test_missing_input_has_an_independently_validated_json_envelope(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main([
        "--json",
        "audit",
        str(tmp_path / "input.pdf"),
        "--pdf-target",
        "ua1",
        "--verapdf",
        str(tmp_path / "missing-tool"),
    ])
    assert code == 3
    captured = capsys.readouterr()
    payload = assert_cli_schema(captured.out)
    assert payload["kind"] == "result"
    assert payload["outcome_kind"] == "execution-failure"
    assert payload["payload"]["inputs"][0]["failure"]["code"] == "io-failure"
    assert not payload["payload"]["inputs"][0]["reports"]
    assert not captured.err
