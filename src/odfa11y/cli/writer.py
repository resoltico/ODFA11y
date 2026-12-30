# SPDX-License-Identifier: AGPL-3.0-only
"""The only owner of command stdout and stderr writes."""

import os
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TextIO


class OutputUnavailable(Exception):
    """The selected stream could not deliver a command response."""


@dataclass(slots=True)
class _Delivery:
    owned: tuple[TextIO | None, ...]
    failed: list[TextIO] = field(default_factory=list)

    def abandon(self, target: TextIO) -> None:
        self.failed.append(target)
        if any(target is stream for stream in self.owned):
            # Leave shutdown to flush its pending buffer into a harmless sink.
            with suppress(OSError, ValueError, AttributeError, KeyboardInterrupt):
                descriptor = target.fileno()
                sink = os.open(os.devnull, os.O_WRONLY)
                if sink == descriptor:
                    # Opening devnull filled the vacant descriptor. Keep it through shutdown.
                    return
                try:
                    os.dup2(sink, descriptor)
                finally:
                    os.close(sink)


_delivery: ContextVar[_Delivery | None] = ContextVar("cli_delivery", default=None)


@contextmanager
def delivery(*, process_owned: bool) -> Generator[None]:
    """Distinguish process shutdown streams from an embedding caller's streams."""
    owned = (
        tuple(
            current
            for current, original in (
                (sys.stdout, sys.__stdout__),
                (sys.stderr, sys.__stderr__),
            )
            if current is original
        )
        if process_owned
        else ()
    )
    token = _delivery.set(_Delivery(owned))
    try:
        yield
    finally:
        _delivery.reset(token)


@contextmanager
def _writing(target: TextIO | None) -> Generator[TextIO]:
    delivery = _delivery.get()
    if target is None or (delivery and any(target is stream for stream in delivery.failed)):
        raise OutputUnavailable
    try:
        yield target
    except (OSError, ValueError, KeyboardInterrupt, OutputUnavailable) as error:
        if delivery is not None:
            delivery.abandon(target)
        if isinstance(error, KeyboardInterrupt):
            raise
        raise OutputUnavailable from error


def _complete_write[T: (str, bytes)](write: Callable[[T], int], value: T) -> None:
    if write(value) != len(value):
        raise OutputUnavailable


def _write(target: TextIO, text: str, *, flush: bool) -> None:
    with _writing(target) as stream:
        _complete_write(stream.write, text)
        if flush:
            stream.flush()


def out(text: str, *, end: str = "\n") -> None:
    _write(sys.stdout, text + end, flush=True)


def err(text: str, *, end: str = "\n", stream: TextIO | None = None, flush: bool = False) -> None:
    _write(stream if stream is not None else sys.stderr, text + end, flush=flush)


def utf8(data: bytes) -> None:
    with _writing(sys.stdout) as stream:
        if buffer := getattr(stream, "buffer", None):
            _complete_write(buffer.write, data)
            buffer.flush()
        else:
            # In-process redirection can supply a Unicode-only stream.
            _complete_write(stream.write, data.decode("utf-8"))
            stream.flush()
