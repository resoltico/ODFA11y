# SPDX-License-Identifier: AGPL-3.0-only
"""The command-line boundary owns process-level interruption policy."""

import signal
import threading
from contextlib import ExitStack

from odfa11y.api import CancelRequest, NativeTools

from .commands import main as run_command


def main(argv: list[str] | None = None, *, native_tools: NativeTools | None = None) -> int:
    """Run the CLI within the caller's stream and signal policy."""
    return run_command(argv, native_tools=native_tools)


def console_main() -> int:
    """Own process streams and request cooperative standalone cancellation."""
    if threading.current_thread() is not threading.main_thread():
        return run_command(process_owned=True)
    cancel = CancelRequest()

    def interrupt(_number, _frame) -> None:
        cancel.request()

    events = [signal.SIGINT, signal.SIGTERM]
    if (break_event := getattr(signal, "SIGBREAK", None)) is not None:
        events.append(break_event)
    with ExitStack() as lifetime:
        for event in events:
            previous = signal.signal(event, interrupt)
            lifetime.callback(signal.signal, event, previous)
        return run_command(process_owned=True, cancel=cancel)


__all__ = ["main"]
