# SPDX-License-Identifier: AGPL-3.0-only
"""The only owner of command stdout and stderr writes."""

import io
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
    interrupted_progress: TextIO | None = None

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
def _writing(target: TextIO | None, *, abandon_on_interrupt: bool = True) -> Generator[TextIO]:
    delivery = _delivery.get()
    if target is None or (delivery and any(target is stream for stream in delivery.failed)):
        raise OutputUnavailable
    try:
        yield target
    except KeyboardInterrupt:
        if abandon_on_interrupt and delivery is not None:
            delivery.abandon(target)
        raise
    except (OSError, ValueError, OutputUnavailable) as error:
        if delivery is not None:
            delivery.abandon(target)
        raise OutputUnavailable from error


def _complete_write[T: (str, bytes)](write: Callable[[T], int | None], value: T) -> None:
    if write(value) != len(value):
        raise OutputUnavailable


def _write(target: TextIO, text: str, *, flush: bool) -> None:
    with _writing(target) as stream:
        _complete_write(stream.write, text)
        if flush:
            stream.flush()


def out(text: str, *, end: str = "\n") -> None:
    _write(sys.stdout, text + end, flush=True)


def err(text: str, *, end: str = "\n", flush: bool = False) -> None:
    stream = sys.stderr
    delivery = _delivery.get()
    if stream is not None and delivery is not None and delivery.interrupted_progress is stream:
        delivery.interrupted_progress = None
        text = "\n" + text
    _write(stream, text + end, flush=flush)


def progress(text: str, *, stream: TextIO) -> None:
    """Emit one optional line without treating cancellation as failure of stderr."""
    raw = _unbuffered_terminal_sink(stream)
    began = False

    def write(value: str) -> int:
        nonlocal began
        if raw is None:
            began = True
            return stream.write(value)
        encoded = value.replace("\n", os.linesep).encode(
            stream.encoding or "utf-8", stream.errors or "strict"
        )
        began = True
        _complete_write(raw.write, encoded)
        return len(value)

    with _writing(stream, abandon_on_interrupt=False):
        try:
            if raw is not None:
                # Preserve earlier text output without buffering this optional line.
                stream.flush()
            _complete_write(write, text + "\n")
            if raw is None:
                stream.flush()
        except KeyboardInterrupt:
            if began and (delivery := _delivery.get()) is not None:
                # The interrupted line may be partial. Separate the next diagnostic.
                delivery.interrupted_progress = stream
            raise


def _unbuffered_terminal_sink(stream: TextIO) -> io.RawIOBase | None:
    if isinstance(stream, io.TextIOWrapper):
        buffer = stream.buffer
        if isinstance(buffer, io.BufferedWriter | io.BufferedRandom):
            buffer = buffer.raw
        if isinstance(buffer, io.RawIOBase):
            return buffer
    return None


def utf8(data: bytes) -> None:
    with _writing(sys.stdout) as stream:
        if buffer := getattr(stream, "buffer", None):
            _complete_write(buffer.write, data)
            buffer.flush()
        else:
            # In-process redirection can supply a Unicode-only stream.
            _complete_write(stream.write, data.decode("utf-8"))
            stream.flush()
