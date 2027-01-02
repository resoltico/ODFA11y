# SPDX-License-Identifier: AGPL-3.0-only
"""Check validator-dependent integration prerequisites before native authoring or export."""

import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from time import monotonic

import pytest

from odfa11y.evidence.redact import redacted_diagnostic
from odfa11y.native import process


@pytest.fixture
def required_verapdf(
    external_tool: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    external_tool("verapdf")
    original = process._version_probe
    test = request.node
    assert isinstance(test, pytest.Item)

    def record_probe(
        command: list[str],
        timeout: float,
        runner: Callable[..., process.ToolRun],
        env: Mapping[str, str] | None,
        checkpoint: process.Checkpoint | None,
    ) -> process.ToolRun | None:
        if Path(command[0]).stem.casefold() != "verapdf":
            return original(command, timeout, runner, env, checkpoint)

        run = process.bind_runner(runner, checkpoint) if runner is process.run_bounded else runner

        def observed(*args, **kwargs) -> process.ToolRun:
            start = monotonic()
            try:
                result = run(*args, **kwargs)
            except (OSError, subprocess.TimeoutExpired) as error:
                message = f"{type(error).__name__} after {monotonic() - start:.2f} s"
                test.add_report_section("call", "veraPDF version probe", message)
                raise
            message = (
                f"exit={result.returncode} seconds={monotonic() - start:.2f} "
                f"stdout_eof={result.stdout_eof} stderr_eof={result.stderr_eof} "
                f"stdout_truncated={result.stdout_truncated} "
                f"stderr_truncated={result.stderr_truncated}\n"
                f"stdout={redacted_diagnostic(result.stdout[:1000])!r}\n"
                f"stderr={redacted_diagnostic(result.stderr[:1000])!r}"
            )
            test.add_report_section("call", "veraPDF version probe", message)
            return result

        return original(command, timeout, observed, env, checkpoint)

    monkeypatch.setattr(process, "_version_probe", record_probe)
