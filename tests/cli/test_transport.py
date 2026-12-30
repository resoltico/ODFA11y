# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise transport selection, literal operands and exact stdout from real processes."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from wcwidth import wcswidth

from odfa11y.cli import main
from tests.fixtures.schema import assert_cli_schema
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize(
    ("arguments", "exit_code", "kind", "scope"),
    [
        ([], 4, "invocation-error", None),
        (["--help"], 0, "help", None),
        (["--version"], 0, "version", None),
        (["--", "--version"], 4, "invocation-error", None),
        (["--", "audit", "--help"], 0, "help", "audit"),
        (["--", "audit", "--json", "--help"], 4, "invocation-error", None),
        (["evidence", "verify", "--help"], 0, "help", "evidence verify"),
        (["unknown", "--help"], 4, "invocation-error", None),
        (["evidence", "unknown", "--help"], 4, "invocation-error", "evidence"),
        (["audit", "--json", "--help"], 4, "invocation-error", None),
        (["audit"], 4, "invocation-error", "audit"),
        (["audit", "--bad-option", "file.odt"], 4, "invocation-error", "audit"),
        (
            ["evidence", "verify", "bundle", "--bad-option"],
            4,
            "invocation-error",
            "evidence verify",
        ),
        (["unknown", "--bad-option"], 4, "invocation-error", None),
        (["audit", "file.odt", "--limit", "0"], 4, "invocation-error", "audit"),
        (["audit", "file.odt", "--rule", "UNKNOWN"], 4, "invocation-error", "audit"),
    ],
)
def test_machine_dispatch(arguments, exit_code, kind, scope, capsys) -> None:
    assert main(["--json", *arguments]) == exit_code
    captured = capsys.readouterr()
    response = assert_cli_schema(captured.out)
    assert response["kind"] == kind
    assert response.get("command") == scope
    assert not captured.err


def test_literal_selector_named_hyphen_and_raw_output(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    make_minimal_odt(tmp_path / "--json")
    assert main(["--json", "audit", "--", "--json"]) == 0
    captured = capsys.readouterr()
    assert assert_cli_schema(captured.out)["payload"]["inputs"][0]["source_name"] == "--json"

    assert main(["plan", "create", "--output", "-", "--", "--json"]) == 0
    captured = capsys.readouterr()
    assert tomllib.loads(captured.out)["plan"]["schema_version"] == 2
    assert not captured.err
    assert not Path("-").exists()

    assert main(["--json", "plan", "create", "--output", "-", "--", "--json"]) == 4
    captured = capsys.readouterr()
    assert assert_cli_schema(captured.out)["kind"] == "invocation-error"
    assert not captured.err

    assert main(["--json", "plan", "create", "--output", "./-", "--", "--json"]) == 0
    captured = capsys.readouterr()
    assert assert_cli_schema(captured.out)["payload"]["output"]["state"] == "published"
    assert tomllib.loads(Path("-").read_text(encoding="utf-8"))["plan"]["schema_version"] == 2


def test_restrictive_redirects_keep_utf8_machine_output_and_escape_human_paths(tmp_path) -> None:
    source = make_minimal_odt(tmp_path / "notice-車-עברית.odt")
    environment = {**os.environ, "PYTHONIOENCODING": "ascii:strict", "NO_COLOR": "1"}
    human = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [sys.executable, "-m", "odfa11y", "audit", str(source)],
        env=environment,
        capture_output=True,
        check=False,
    )
    machine = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [sys.executable, "-m", "odfa11y", "--json", "audit", str(source)],
        env=environment,
        capture_output=True,
        check=False,
    )
    assert human.returncode == machine.returncode == 0
    assert human.stdout.decode("ascii").count(r"\u8eca") >= 1
    assert not human.stderr
    assert not machine.stderr
    value = assert_cli_schema(machine.stdout.decode("utf-8", errors="strict"))
    assert value["payload"]["inputs"][0]["source_name"] == source.name


@pytest.mark.skipif(os.name == "nt", reason="POSIX bytes argv")
def test_nonunicode_argv_is_refused_before_any_file_lookup() -> None:
    result = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [os.fsencode(sys.executable), b"-m", b"odfa11y", b"--json", b"audit", b"raw-\xff.odt"],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 4
    assert not result.stderr
    value = assert_cli_schema(result.stdout.decode("utf-8", errors="strict"))
    assert value["kind"] == "invocation-error"
    assert r"raw-\udcff.odt" in value["failure"]["message"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX pipe descriptor inheritance")
def test_broken_pipe_is_a_transport_failure_without_a_traceback() -> None:
    read, write = os.pipe()
    os.close(read)
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "odfa11y", "--json", "--version"],
            stdout=write,
            stderr=subprocess.PIPE,
        )
    finally:
        os.close(write)
    _, stderr = process.communicate(timeout=10)
    assert process.returncode == 3
    assert not stderr


@pytest.mark.parametrize("option", ["--help", "--version", "--json"])
def test_human_root_terminator_does_not_dispatch_literal_options(option, capsys) -> None:
    assert main(["--", option]) == 4
    captured = capsys.readouterr()
    assert not captured.out
    assert "error:" in captured.err


@pytest.mark.parametrize(
    ("arguments", "columns", "code", "scope"),
    [
        (["audit", "--width", "30", "--bad-option", "source.odt"], "180", 4, "audit"),
        (["audit", "--width", "30"], "180", 4, "audit"),
        (["audit", "--bad-option", "source.odt"], "30", 4, "audit"),
        (["audit", "--width", "30", "--help"], "180", 0, "audit"),
        (["audit", "--help"], "30", 0, "audit"),
        (["evidence", "verify", "bundle", "--bad-option"], "30", 4, "evidence verify"),
        (["evidence", "verify", "--help"], "30", 0, "evidence verify"),
    ],
)
def test_human_usage_and_help_keep_leaf_scope_and_width(
    arguments, columns, code, scope, capsys, *, monkeypatch
) -> None:
    monkeypatch.setenv("COLUMNS", columns)
    assert main(arguments) == code
    observed = capsys.readouterr()
    text, other = (observed.err, observed.out) if code else (observed.out, observed.err)
    assert not other
    assert " ".join(text.split()).startswith(f"usage: odfa11y {scope} ")
    assert all(wcswidth(line) <= 30 for line in text.splitlines())
    if "--bad-option" in arguments:
        assert "unrecognized arguments: --bad-option" in " ".join(text.split())


def test_option_like_path_after_leaf_terminator_reaches_audit(
    tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    make_minimal_odt(tmp_path / "--bad-option")
    assert main(["--json", "audit", "--", "--bad-option"]) == 0
    captured = capsys.readouterr()
    payload = assert_cli_schema(captured.out)["payload"]
    assert payload["inputs"][0]["source_name"] == "--bad-option"
    assert not captured.err
