# SPDX-License-Identifier: AGPL-3.0-only
"""Acquire bounded veraPDF XML without interpreting PDF validation semantics."""

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from odfa11y.errors import ToolFailure
from odfa11y.native.process import Checkpoint, bind_runner, find_executable, run_bounded
from odfa11y.native.tools import VeraPdf
from odfa11y.tool_timeout import Timeout


@dataclass(frozen=True, slots=True)
class ValidationOutput:
    xml: bytes
    diagnostics: str
    returncode: int


def find_verapdf(
    requested: str | Path | None = None, *, checkpoint: Checkpoint | None = None
) -> str:
    """Locate the veraPDF executable.

    Returns
    -------
    str
        The executable path.

    """
    return find_executable(requested, ("verapdf",), checkpoint=checkpoint)


def run_verapdf(
    pdf: str | Path,
    *,
    tool: VeraPdf,
    flavour: str,
    timeout: float,
    max_report_bytes: int,
    checkpoint: Checkpoint | None = None,
) -> ValidationOutput:
    """Run the selected validator and return complete XML output and bounded diagnostics.

    Interpretation of a completed report belongs to the caller, including noncompliance
    reports returned with a nonzero process status.
    """
    timeout = Timeout(timeout)
    command = [
        tool.executable,
        "-f",
        flavour,
        "--format",
        "xml",
        "--loglevel",
        "0",
        str(Path(pdf).resolve()),
    ]
    runner = bind_runner(run_bounded, checkpoint)
    try:
        if tool.locale is None:
            completed = runner(command, timeout=timeout, max_output=max_report_bytes)
        else:
            completed = runner(
                command,
                timeout=timeout,
                max_output=max_report_bytes,
                env=tool.locale.child_environment(),
            )
    except subprocess.TimeoutExpired as exc:
        msg = f"veraPDF timed out after {timeout} s"
        raise ToolFailure(msg) from exc
    diagnostics = completed.stderr.strip()
    if not completed.stdout_eof:
        msg = "veraPDF stdout capture ended without a confirmed EOF."
        raise ToolFailure(msg, details=diagnostics)
    if completed.stdout_truncated:
        msg = f"veraPDF output exceeded {max_report_bytes} bytes"
        raise ToolFailure(msg, details=diagnostics)
    if completed.returncode not in {0, 1} or (
        completed.returncode == 1 and not completed.stdout_bytes.strip()
    ):
        msg = f"veraPDF failed (exit status {completed.returncode})."
        raise ToolFailure(msg, details=diagnostics)
    return ValidationOutput(completed.stdout_bytes, completed.stderr, completed.returncode)


class Validator(Protocol):
    """The raw validator operation accepted by native consumers."""

    def __call__(
        self,
        pdf: str | Path,
        *,
        tool: VeraPdf,
        timeout: float,
        max_report_bytes: int,
        flavour: str,
    ) -> ValidationOutput: ...
