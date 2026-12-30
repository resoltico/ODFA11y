# SPDX-License-Identifier: AGPL-3.0-only
"""Append terminal-only progress without contaminating machine output."""

import sys

lazy from odfa11y.api import ProgressEvent, ProgressObserver

from .text import display_text, terminal_text
from .writer import OutputUnavailable, progress


def progress_callback(output_format: str, *, width: int | None = None) -> ProgressObserver | None:
    """Create a plain stderr observer for text commands with an interactive terminal.

    A closed or failing progress stream disables only progress. Callbacks must not
    raise other exceptions: programming failures and interruption remain visible.

    Returns
    -------
    ProgressObserver | None
        A typed progress-event observer, or None for redirected stderr and machine output.

    """
    stream = sys.stderr
    if output_format != "text" or stream is None or not stream.isatty():
        return None
    enabled = True

    def emit(event: ProgressEvent) -> None:
        nonlocal enabled
        if enabled:
            try:
                label = event.step.label
                item = f"[{terminal_text(event.item)}] " if event.item is not None else ""
                line = f"Progress: {item}{terminal_text(label)}: {terminal_text(event.state)}"
                progress(display_text(line, width, encoding=stream.encoding), stream=stream)
            except OutputUnavailable:
                enabled = False
            except KeyboardInterrupt:
                enabled = False
                raise

    return emit
