# SPDX-License-Identifier: AGPL-3.0-only
"""The only owner of command stdout and stderr writes."""

import os
import sys
from collections.abc import Callable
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


def _complete_write[T: (str, bytes)](write: Callable[[T], int], value: T) -> None:
    if write(value) != len(value):
        raise OutputUnavailable


def _write(target: TextIO, text: str, *, flush: bool) -> None:
    if target is None:
        raise OutputUnavailable
    try:
        _complete_write(target.write, text)
        if flush:
            target.flush()
    except KeyboardInterrupt:
        if target is sys.stdout:
            _discard_stdout()
        raise
    except (OSError, ValueError, OutputUnavailable) as error:
        if target is sys.stdout:
            _discard_stdout()
        raise OutputUnavailable from error


def out(text: str, *, end: str = "\n") -> None:
    _write(sys.stdout, text + end, flush=True)


def err(text: str, *, end: str = "\n", stream: TextIO | None = None, flush: bool = False) -> None:
    _write(stream if stream is not None else sys.stderr, text + end, flush=flush)


def utf8(data: bytes) -> None:
    target = sys.stdout
    if target is None:
        raise OutputUnavailable
    try:
        if buffer := getattr(target, "buffer", None):
            _complete_write(buffer.write, data)
            buffer.flush()
        else:
            # In-process redirection can supply a Unicode-only stream.
            text = data.decode("utf-8")
            _complete_write(target.write, text)
            target.flush()
    except (OSError, ValueError, KeyboardInterrupt, OutputUnavailable) as error:
        _discard_stdout()
        raise OutputUnavailable from error
