# SPDX-License-Identifier: AGPL-3.0-only
"""The command-line boundary owns process-level interruption policy."""

import signal
import threading

from odfa11y.api import NativeTools

from .commands import main as run_command


def _interrupt(_number, _frame) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None, *, native_tools: NativeTools | None = None) -> int:
    """Run the CLI within the caller's stream and signal policy."""
    return run_command(argv, native_tools=native_tools)


def console_main() -> int:
    """Own process streams and translate SIGTERM for the standalone CLI."""
    if threading.current_thread() is not threading.main_thread():
        return run_command(process_owned=True)
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        return run_command(process_owned=True)
    finally:
        signal.signal(signal.SIGTERM, previous)


__all__ = ["main"]
