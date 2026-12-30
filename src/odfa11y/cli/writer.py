# SPDX-License-Identifier: AGPL-3.0-only
"""The only owner of command stdout and stderr writes."""

import io
import os
import select
import stat
import sys
from collections.abc import Buffer, Callable, Generator
from contextlib import ExitStack, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import TextIO

from odfa11y import api

lazy from . import posix_output, windows_output

_WAIT_MS = 50
_STOP_OUTPUT_TIME = 0.25


class OutputUnavailable(Exception):
    """The selected stream could not deliver a command response."""


@dataclass(slots=True)
class _Delivery:
    owned: tuple[TextIO | None, ...]
    cancel: api.CancelRequest | None
    output_deadline: float | None = None
    terminal_stream: TextIO | None = None
    failed: list[TextIO] = field(default_factory=list)
    interrupted_progress: TextIO | None = None
    progress_scope: ExitStack = field(default_factory=ExitStack)
    progress_started: bool = False
    posix_writer: posix_output.OutputWriter | None = None

    def check_output(self) -> None:
        if self.output_deadline is None:
            if self.cancel is not None:
                self.cancel.check()
        elif monotonic() >= self.output_deadline:
            raise OutputUnavailable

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
        return _write_progress_bytes(delivery, raw, raw_write, data)

    try:
        # Distinguish an actual startup write failure from a configuration fault.
        with _writing(stream):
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
def delivery(*, process_owned: bool, cancel: api.CancelRequest | None = None) -> Generator[None]:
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
    current = _Delivery(owned, cancel)
    token = _delivery.set(current)
    try:
        with current.progress_scope:
            yield
    finally:
        try:
            if current.posix_writer is not None:
                with suppress(OSError):
                    current.posix_writer.close()
        finally:
            _delivery.reset(token)


def stopped_operation() -> bool:
    """Whether an operation checkpoint already handled the requested stop."""
    state = _delivery.get()
    return bool(state and state.cancel and state.cancel.observed)


def check_response(*, stopped: bool) -> None:
    """Treat a new response interruption separately from a typed operation stop."""
    state = _delivery.get()
    if not stopped and state is not None and state.cancel is not None:
        state.cancel.check()


@contextmanager
def bounded_output(*, enabled: bool = True) -> Generator[None]:
    """Allow one response or diagnostic after cancellation under an independent deadline."""
    state = _delivery.get()
    if not enabled or state is None or state.cancel is None:
        yield
        return
    previous = state.output_deadline
    if previous is None:
        state.output_deadline = monotonic() + _STOP_OUTPUT_TIME
    try:
        yield
    finally:
        state.output_deadline = previous


def _raw_write(
    state: _Delivery, raw: io.FileIO, write: Callable[[Buffer], int | None], data: Buffer
) -> int | None:
    cancel = state.cancel
    if cancel is None:
        return write(data)
    check = state.check_output
    descriptor = raw.fileno()
    mode = os.fstat(descriptor).st_mode
    pipe = stat.S_ISFIFO(mode)
    if os.name == "nt":
        if pipe:
            return windows_output.write_pipe(descriptor, data, check)
    elif pipe or stat.S_ISSOCK(mode) or raw.isatty():
        if os.get_blocking(descriptor):
            if state.posix_writer is None:
                state.posix_writer = posix_output.OutputWriter()
            return state.posix_writer.write(descriptor, data, check)
        return _polling_write(descriptor, write, data, check)
    check()
    return write(data)


def _polling_write(
    descriptor: int,
    write: Callable[[Buffer], int | None],
    data: Buffer,
    check: Callable[[], None],
) -> int:
    poller = None
    while True:
        check()
        count = write(data)
        check()
        if count is not None:
            return count
        if poller is None:
            poller = select.poll()
            poller.register(descriptor, select.POLLOUT)
        poller.poll(_WAIT_MS)


def _write_progress_bytes(
    state: _Delivery, raw: io.RawIOBase, write: Callable[[Buffer], int | None], data: Buffer
) -> int:
    view = memoryview(data)
    size = view.nbytes
    if isinstance(raw, io.FileIO) and os.name == "posix" and state.cancel is not None:
        # This lane bypasses BufferedWriter and owns any unsent suffix.
        body = view.cast("B")
        offset = 0
        while offset < size:
            count = _raw_write(state, raw, write, body[offset:])
            if not count:
                raise OutputUnavailable
            offset += count
        return size
    count = _raw_write(state, raw, write, data) if isinstance(raw, io.FileIO) else write(data)
    if count != size:
        raise OutputUnavailable
    return size


@contextmanager
def _cancellable_file(state: _Delivery | None, stream: TextIO) -> Generator[None]:
    if (
        state is None
        or state.cancel is None
        or not any(stream is target for target in state.owned)
        or not isinstance(stream, io.TextIOWrapper)
    ):
        yield
        return
    buffer = stream.buffer
    raw = buffer.raw if isinstance(buffer, io.BufferedWriter | io.BufferedRandom) else buffer
    if os.name == "nt" and not isinstance(raw, io.FileIO):
        # WindowsConsoleIO is synchronous. Retain the delivery checkpoint
        # on each side without replacing its encoder or console handle.
        state.check_output()
        yield
        state.check_output()
        return
    if stream is state.terminal_stream or not isinstance(raw, io.FileIO) or "write" in vars(raw):
        yield
        return
    write = raw.write
    raw.write = lambda data: _raw_write(state, raw, write, data)
    try:
        yield
    finally:
        del raw.write


@contextmanager
def _writing(target: TextIO | None, *, abandon_on_interrupt: bool = True) -> Generator[TextIO]:
    delivery = _delivery.get()
    if target is None or (delivery and any(target is stream for stream in delivery.failed)):
        raise OutputUnavailable
    try:
        with _cancellable_file(delivery, target):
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
