# SPDX-License-Identifier: AGPL-3.0-only
"""The command-line boundary owns process-level interruption policy."""

import signal
import threading

from odfa11y.api import NativeTools

from .commands import main as run_command


def _interrupt(_number, _frame) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None, *, native_tools: NativeTools | None = None) -> int:
    return _run(argv, native_tools, process_owned=False)


def console_main() -> int:
    """Use process-owned output for the console script and module entry point."""
    return _run(None, None, process_owned=True)


def _run(argv: list[str] | None, native_tools: NativeTools | None, *, process_owned: bool) -> int:
    if threading.current_thread() is not threading.main_thread():
        return run_command(argv, native_tools=native_tools, process_owned=process_owned)
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        return run_command(argv, native_tools=native_tools, process_owned=process_owned)
    finally:
        signal.signal(signal.SIGTERM, previous)


__all__ = ["main"]
