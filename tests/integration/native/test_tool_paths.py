# SPDX-License-Identifier: AGPL-3.0-only
"""Real CLI tool selection agrees across version discovery and execution."""

import os
import shlex
from collections.abc import Callable
from pathlib import Path

import pytest

from odfa11y import verify_evidence
from odfa11y.cli import main
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import cli_payload
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.skipif(os.name != "posix", reason="launcher controls use POSIX shell wrappers")
@pytest.mark.usefixtures("required_verapdf")
@pytest.mark.parametrize("selection", ["cli-relative", "config-relative", "path-name"])
def test_real_cli_native_launcher_selection(
    tmp_path: Path,
    external_tool: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    selection: str,
) -> None:
    binaries = {
        "office-control": external_tool("soffice", "libreoffice"),
        "validator-control": external_tool("verapdf"),
    }
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source))
    cwd = tmp_path / "working"
    cwd.mkdir()
    args = [
        "--json",
        "run",
        str(source),
        "--plan",
        str(plan),
        "--output-dir",
        str(tmp_path / "bundle"),
        "--profile",
        "production",
        "--quiet",
    ]
    directory = _select_launchers(tmp_path, cwd, selection, args, monkeypatch)
    for name, executable in binaries.items():
        launcher = directory / name
        log = shlex.quote(str(tmp_path / f"{name}.log"))
        command = shlex.quote(str(Path(executable).absolute()))
        launcher.write_text(
            f'#!/bin/sh\nprintf "%s|%s\\n" "$0" "$1" >> {log}\nexec {command} "$@"\n'
        )
        launcher.chmod(0o700)

    monkeypatch.chdir(cwd)
    assert main(args) == 0
    run = cli_payload(capsys.readouterr().out)["record"]
    assert run["toolchain"]["libreoffice"]["version"] != "unknown"
    assert run["toolchain"]["verapdf"]["version"] != "unknown"
    for name, calls in (("office-control", 3), ("validator-control", 2)):
        history = (tmp_path / f"{name}.log").read_text().splitlines()
        assert len(history) == calls
        selected, version_option = history[0].split("|")
        selected_path = Path(selected)
        assert version_option == "--version"
        assert selected_path.is_absolute()
        assert selected_path.samefile(directory / name)
        assert all(entry.split("|")[0] == selected for entry in history[1:])
    verified = verify_evidence(tmp_path / "bundle")
    assert verified.integrity == verified.run_format == verified.completeness == "passed"


def _select_launchers(
    tmp_path: Path, cwd: Path, selection: str, args: list[str], monkeypatch: pytest.MonkeyPatch
) -> Path:
    if selection == "cli-relative":
        args.extend(("--soffice", "./office-control", "--verapdf", "./validator-control"))
        return cwd
    if selection == "config-relative":
        config = tmp_path / "settings" / "workflow.toml"
        config.parent.mkdir()
        config.write_text(
            '[workflow]\nsoffice = "launchers/office-control"\n'
            'verapdf = "launchers/validator-control"\n'
        )
        args.extend(("--config", "../settings/workflow.toml"))
        directory = config.parent / "launchers"
    else:
        directory = cwd / "path-bin"
        monkeypatch.setenv("PATH", os.pathsep.join(("path-bin", os.environ["PATH"])))
        args.extend(("--soffice", "office-control", "--verapdf", "validator-control"))
        for name in ("office-control", "validator-control"):
            shadow = cwd / name
            shadow.write_text("#!/bin/sh\nexit 91\n")
            shadow.chmod(0o700)
    directory.mkdir()
    return directory
