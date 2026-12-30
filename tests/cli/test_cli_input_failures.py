# SPDX-License-Identifier: AGPL-3.0-only
"""CLI input refusals terminate promptly and preserve independent audit results."""

import os
import select
import stat
import subprocess
import sys
from dataclasses import replace
lazy from pathlib import Path

import pytest
from pypdf.generic import EncodedStreamObject, NameObject, StreamObject

from odfa11y.application.compare import is_pdf
from odfa11y.application.native import NativeTools
from odfa11y.cli import main
from odfa11y.rules import registry as rules
from tests.fixtures.native import refusing
from tests.fixtures.pdf import register, tagged_writer, text_pdf
from tests.fixtures.schema import assert_cli_schema, cli_payload
from tests.fixtures.writer import make_minimal_odt


def _run_cli_after_startup(arguments: list[str]) -> subprocess.CompletedProcess[str]:
    # Separate interpreter startup from the deadline for refusing the FIFO.
    startup = """
import os
import sys
from odfa11y.cli import main
ready = int(sys.argv.pop(1))
os.write(ready, b"1")
os.close(ready)
raise SystemExit(main())
"""
    read_end, write_end = os.pipe()
    with os.fdopen(read_end, "rb") as ready, os.fdopen(write_end, "wb") as notify:
        command = [sys.executable, "-c", startup, str(notify.fileno()), *arguments]
        with subprocess.Popen(
            command,
            pass_fds=(notify.fileno(),),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            notify.close()
            try:
                readable, _, _ = select.select([ready], [], [], 30)
                assert readable, "CLI child did not initialize"
                assert ready.read(1) == b"1", "CLI child exited during startup"
                stdout, stderr = process.communicate(timeout=3)
            finally:
                if process.poll() is None:
                    process.kill()
    assert process.returncode is not None
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


@pytest.mark.parametrize("operand", ["audit", "source", "candidate"])
def test_fifo_refuses_before_deadline(tmp_path: Path, operand: str) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX FIFO; Windows file-kind tests run separately")
    long_directory = tmp_path / ("long-location-" + "x" * 90)
    long_directory.mkdir()
    fifo = long_directory / "input"
    os.mkfifo(fifo)
    regular = make_minimal_odt(tmp_path / "regular.odt")
    before = regular.read_bytes()
    executable = tmp_path / "unavailable-tool"
    diff = tmp_path / "diff"
    arguments = (
        ["audit", str(fifo)]
        if operand == "audit"
        else [
            "compare",
            str(fifo if operand == "source" else regular),
            str(fifo if operand == "candidate" else regular),
            "--soffice",
            str(executable),
            "--diff-dir",
            str(diff),
        ]
    )
    result = _run_cli_after_startup(["--json", *arguments])
    assert result.returncode == 2
    assert not result.stderr
    frame = assert_cli_schema(result.stdout)
    assert frame["command"] == ("audit" if operand == "audit" else "compare")
    assert frame["outcome_kind"] == "errors"
    payload = frame["payload"]
    failure = payload["inputs"][0]["failure"] if operand == "audit" else payload["failure"]
    assert failure["code"] == "invalid-package"
    assert "regular file" in failure["message"]
    assert stat.S_ISFIFO(fifo.lstat().st_mode)
    assert not diff.exists()
    assert regular.read_bytes() == before


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_audit_retains_before_and_after_results_with_strongest_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], output_format: str
) -> None:
    first = make_minimal_odt(tmp_path / "first.odt", features={"with_plain_email": True})
    last = make_minimal_odt(tmp_path / "last.odt", features={"with_image_without_alt": True})
    missing = tmp_path / "missing.odt"
    assert (
        main([
            *(["--json"] if output_format == "json" else []),
            "audit",
            str(first),
            str(missing),
            str(last),
            "--strict",
        ])
        == 3
    )
    output = capsys.readouterr()
    if output_format == "json":
        assert not output.err
        payload = cli_payload(output.out)
        assert payload["inspection_outcome"] == "execution-failure"
        assert payload["inputs"][1]["failure"]["code"] == "io-failure"
        reports = [report for item in payload["inputs"] for report in item["reports"]]
        assert [report["subject"] for report in reports] == [str(first), str(last)]
        assert reports[0]["summary"]["errors"] == 0
        assert reports[1]["summary"]["errors"] > 0
    else:
        assert str(missing) in output.err.replace("\n", "")
        assert "One or more requested audits could not complete (exit 3" in output.out
        assert str(first) in output.out.replace("\n", "")
        assert str(last) in output.out.replace("\n", "")
        assert rules.GRAPHIC001.id in output.out


def test_sniff_regular_alias_and_directory(tmp_path: Path) -> None:
    source = text_pdf(tmp_path / "source", [["Regular"]])
    alias = tmp_path / "alias"
    alias.symlink_to(source)
    assert is_pdf(source)
    assert is_pdf(alias)
    assert main(["audit", str(tmp_path)]) == 2


def test_sniff_checks_opened_file_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = text_pdf(tmp_path / "source", [["Regular"]])
    directory_info = tmp_path.stat()
    monkeypatch.setattr(os, "fstat", lambda _: directory_info)
    assert main(["audit", str(source)]) == 2


def test_strict_gate_is_separate_from_json_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = make_minimal_odt(tmp_path / "warning.odt", features={"with_plain_email": True})
    assert main(["--json", "audit", str(source), "--strict"]) == 1
    output = capsys.readouterr()
    payload = cli_payload(output.out)
    assert payload["inputs"][0]["reports"][0]["summary"]["errors"] == 0
    assert payload["inspection_outcome"] == "strict-warnings"
    assert assert_cli_schema(output.out)["outcome_kind"] == "strict-warnings"
    assert not output.err


def test_real_unsupported_stream_is_a_structured_audit_and_controlled_compare_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    writer = tagged_writer()
    stream = EncodedStreamObject()
    StreamObject.set_data(stream, b"unsupported content")
    stream[NameObject("/Filter")] = NameObject("/UnestablishedDecode")
    writer.pages[0][NameObject("/Contents")] = register(writer, stream)
    source = tmp_path / "unsupported.pdf"
    writer.write(source)
    before = source.read_bytes()
    assert main(["--json", "audit", str(source)]) == 2
    output = capsys.readouterr()
    report = cli_payload(output.out)["inputs"][0]["reports"][0]
    assert [finding["rule_id"] for finding in report["findings"]] == [rules.PDF001.id]
    assert "Unsupported PDF stream decoding" in report["findings"][0]["message"]
    assert not output.err
    assert main(["compare", str(source), str(source)]) == 3
    output = capsys.readouterr()
    assert "comparison" in output.out.lower()
    assert "Unsupported PDF stream decoding" in output.err
    assert "Traceback" not in output.err
    assert source.read_bytes() == before


def test_compare_preflight_rejects_candidate_before_export(
    native_tools: NativeTools, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    calls = []
    native_tools = replace(native_tools, export=refusing(calls))
    assert main(["compare", str(source), str(tmp_path / "missing")], native_tools=native_tools) == 3
    assert not calls


def test_unreadable_input_continues_to_next_audit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = text_pdf(tmp_path / "blocked.pdf", [["Blocked"]])
    good = make_minimal_odt(tmp_path / "good.odt")
    opener = os.open

    def open_input(path, flags, mode=0o777, *, dir_fd=None) -> int:
        if path == blocked:
            message = "Permission denied"
            raise PermissionError(13, message, str(path))
        return opener(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", open_input)
    assert main(["--json", "audit", str(blocked), str(good)]) == 3
    output = capsys.readouterr()
    assert not output.err
    assert "Permission denied" in cli_payload(output.out)["inputs"][0]["failure"]["message"]
    assert cli_payload(output.out)["inputs"][1]["reports"][0]["subject"] == str(good)


@pytest.mark.parametrize("command", [("run",), ("batch", "run")])
def test_help_explains_profiles_and_timeout(
    capsys: pytest.CaptureFixture[str], command: tuple[str, ...]
) -> None:
    assert main([*command, "--help"]) == 0
    output = " ".join(capsys.readouterr().out.split())
    assert "Default: pdf" in output
    assert "Include independent PDF validation for publication evidence." in output
    assert "Timeout per native call. Default: 120" in output
