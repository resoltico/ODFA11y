# SPDX-License-Identifier: AGPL-3.0-only
"""The only owner of command stdout and stderr writes."""

import os
import sys
from pathlib import Path
from typing import TextIO


class OutputUnavailable(Exception):
    """The selected stream could not deliver a command response."""


def _discard_stdout() -> None:
    try:
        with Path(os.devnull).open("wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    except OSError, ValueError, AttributeError:
        pass


def _write(target: TextIO, text: str, *, flush: bool) -> None:
    if target is None:
        raise OutputUnavailable
    try:
        encoding = target.encoding
        if encoding:
            text = text.encode(encoding, errors="backslashreplace").decode(encoding)
        target.write(text)
        if flush:
            target.flush()
    except (OSError, ValueError) as error:
        if target is sys.stdout:
            _discard_stdout()
        raise OutputUnavailable from error


def out(text: str, *, end: str = "\n") -> None:
    _write(sys.stdout, text + end, flush=True)


def err(text: str, *, end: str = "\n", stream: TextIO | None = None, flush: bool = False) -> None:
    _write(stream if stream is not None else sys.stderr, text + end, flush=flush)


def utf8(text: str) -> None:
    target = sys.stdout
    if target is None:
        raise OutputUnavailable
    try:
        if buffer := getattr(target, "buffer", None):
            buffer.write(text.encode("utf-8"))
            buffer.flush()
        else:
            # In-process redirection can supply a Unicode-only stream.
            target.write(text)
            target.flush()
    except (OSError, ValueError) as error:
        _discard_stdout()
        raise OutputUnavailable from error
