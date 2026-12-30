# SPDX-License-Identifier: AGPL-3.0-only
"""The only owner of command stdout and stderr writes."""

import io
import os
import sys
from collections.abc import Buffer, Callable, Generator
from contextlib import ExitStack, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TextIO


class OutputUnavailable(Exception):
    """The selected stream could not deliver a command response."""


@dataclass(slots=True)
class _Delivery:
    owned: tuple[TextIO | None, ...]
    terminal_stream: TextIO | None = None
    failed: list[TextIO] = field(default_factory=list)
    interrupted_progress: TextIO | None = None
    progress_scope: ExitStack = field(default_factory=ExitStack)
    progress_started: bool = False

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


@contextmanager
def _terminal_writes(delivery: _Delivery, stream: TextIO | None) -> Generator[None]:
    """Bypass the process terminal's byte buffer while preserving its text encoder."""
    if not isinstance(stream, io.TextIOWrapper) or not any(
        stream is owned for owned in delivery.owned
    ):
        yield
        return

    buffer = stream.buffer
    raw = buffer.raw if isinstance(buffer, io.BufferedWriter | io.BufferedRandom) else buffer
    attributes = getattr(buffer, "__dict__", None)
    if not isinstance(raw, io.RawIOBase) or attributes is None or "write" in attributes:
        yield
        return

    raw_write = raw.write
    write_through = stream.write_through

    def write(data: Buffer) -> int:
        size = memoryview(data).nbytes
        if raw_write(data) != size:
            raise OutputUnavailable
        return size

    try:
        # Distinguish an actual startup write failure from a configuration fault.
        with _writing(stream, abandon_on_interrupt=False):
            stream.flush()
        try:
            stream.reconfigure(write_through=True)
        except (OSError, ValueError) as error:
            raise OutputUnavailable from error

        # TextIOWrapper keeps its active encoder and newline translation. Each
        # encoded write goes directly to the raw terminal rather than waiting
        # in a byte buffer that could replay interrupted progress.
        buffer.write = write
        delivery.terminal_stream = stream
        yield
    finally:
        if attributes.get("write") is write:
            del buffer.write
        delivery.terminal_stream = None
        if stream.write_through != write_through and not any(
            stream is target for target in delivery.failed
        ):
            try:
                stream.reconfigure(write_through=write_through)
            except (OSError, ValueError) as error:
                # A configuration failure alone does not establish a failed sink.
                raise OutputUnavailable from error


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
    current = _Delivery(owned)
    token = _delivery.set(current)
    try:
        with current.progress_scope:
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


def progress_terminal() -> TextIO | None:
    """Discover the interactive stream for an optional progress observer."""
    stream = sys.stderr
    if stream is not None:
        with suppress(OSError, ValueError):
            if stream.isatty():
                return stream
    return None


def finish_progress() -> None:
    """Finish terminal adaptation before preparing a command's final response."""
    if (delivery := _delivery.get()) is not None:
        delivery.progress_scope.close()


def progress(text: str, *, stream: TextIO) -> None:
    """Emit one optional line without treating cancellation as failure of stderr."""
    delivery = _delivery.get()
    if delivery is not None and not delivery.progress_started:
        delivery.progress_started = True
        delivery.progress_scope.enter_context(_terminal_writes(delivery, stream))
    began = False

    def write(value: str) -> int:
        nonlocal began
        began = True
        return stream.write(value)

    with _writing(stream, abandon_on_interrupt=False):
        try:
            _complete_write(write, text + "\n")
            stream.flush()
        except KeyboardInterrupt:
            if began and delivery is not None:
                if stream is not delivery.terminal_stream:
                    # Only the caller can decide how to recover its interrupted text buffer.
                    delivery.abandon(stream)
                else:
                    delivery.interrupted_progress = stream
            raise


def utf8(data: bytes) -> None:
    with _writing(sys.stdout) as stream:
        if buffer := getattr(stream, "buffer", None):
            _complete_write(buffer.write, data)
            buffer.flush()
        else:
            # In-process redirection can supply a Unicode-only stream.
            _complete_write(stream.write, data.decode("utf-8"))
            stream.flush()
