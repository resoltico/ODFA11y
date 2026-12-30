# SPDX-License-Identifier: AGPL-3.0-only
"""Every command publishes its use case contract, independent of input cardinality."""

import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

import odfa11y as api
from odfa11y.cli import commands, main, transport
from odfa11y.cli.exit_codes import command_exit
from odfa11y.cli.parser import build_parser
from odfa11y.rules import registry as rules
from tests.batch.test_batch import write_batch_file
from tests.fixtures.documents import Variant, make_flat, make_package
from tests.fixtures.native import native_fakes, refusing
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
            result = api.plan(source)
            arguments = [command, "create", str(source), "--output", str(cli_dir / "plan.toml")]
        case "remediate":
            result = api.remediate(source, api_dir / "reviewed.odt", plan)
            arguments = [command, str(source), str(cli_dir / "reviewed.odt"), "--plan", str(plan)]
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
            assert payload["plan"] == expected
            assert payload["output"]["state"] == "published"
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
    assert main(["--json", "audit", *(str(path) for path in paths)]) == 0
    assert cli_payload(capsys.readouterr().out) == expected


@pytest.mark.parametrize("command", ["pipeline", "verify", "verify-evidence"])
def test_retired_commands_are_refused_without_work(tmp_path: Path, capsys, command: str) -> None:
    assert main([command, str(tmp_path / "missing")]) == 4
    assert not list(tmp_path.iterdir())
    assert not capsys.readouterr().out


def test_every_positional_has_help_and_shared_options_have_one_description() -> None:
    root = build_parser()
    sub = next(action for action in root._actions if action.dest == "command")
    assert isinstance(sub.choices, dict)
    descriptions = {}
    for parser in sub.choices.values():
        for action in parser._actions:
            assert action.help
            for option in action.option_strings:
                descriptions.setdefault(option, set()).add(action.help)
    assert all(len(variants) == 1 for variants in descriptions.values())


@pytest.mark.parametrize("command", COMMANDS)
def test_unknown_output_format_is_a_usage_error(command: str, tmp_path: Path) -> None:
    required = {
        "audit": ["source.odt"],
        "plan": ["create", "source.odt", "--output", str(tmp_path / "p.toml")],
        "remediate": ["source.odt", "out.odt", "--plan", "plan.toml"],
        "export": ["source.odt", "out.pdf"],
        "compare": ["a.pdf", "b.pdf"],
        "run": ["source.odt", "--plan", "plan.toml", "--output-dir", str(tmp_path / "out")],
        "batch": ["batch.toml", "--output-dir", str(tmp_path / "out")],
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


def test_sarif_preflight_happens_before_any_required_native_tool(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    root = tmp_path / "confined"
    root.mkdir()
    calls = []
    native = replace(
        native_fakes(), validator=refusing(calls), locate=refusing(calls), export=refusing(calls)
    )
    with pytest.raises(api.InvalidOption):
        api.audit(
            source, pdf_target=api.PdfTarget.UA1, sarif=api.SarifOptions(root), native_tools=native
        )
    with pytest.raises(api.InvalidOption):
        api.compare(source, source, sarif=api.SarifOptions(root), native_tools=native)
    assert not calls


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


def test_root_exposes_machine_rendering_without_retired_presentation_helpers() -> None:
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
    ):
        assert not hasattr(api, name), name
    assert callable(api.render_json)
    assert callable(api.render_sarif)


def test_batch_invalid_profile_is_refused_before_creating_output(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    (tmp_path / "plan.toml").write_text(plan_header(source))
    batch_file = write_batch_file(tmp_path, [("one", source.name, "plan.toml")])
    with pytest.raises(api.InvalidOption):
        api.batch(batch_file, tmp_path / "output", profile=cast(api.Profile, "source"))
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
    assert cli_payload(capsys.readouterr().out) == assert_record_schema(result)


def test_missing_audit_tool_has_an_independently_validated_json_envelope(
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
    assert payload["kind"] == "invocation-error"
    assert payload["failure"]["outcome_kind"] == "execution-failure"
    assert "inputs" not in payload
    assert not captured.err
