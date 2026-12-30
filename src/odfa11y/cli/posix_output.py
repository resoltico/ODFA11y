# SPDX-License-Identifier: AGPL-3.0-only
"""Isolate blocking writes to inherited POSIX pipes, sockets and terminals."""

import os
import socket
import subprocess
import sys
from array import array
from collections.abc import Buffer, Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from time import monotonic
lazy import fcntl

from .posix_output_worker import ACK, LENGTH_BYTES, READY, WRITE_REQUEST

_WAIT_SECONDS = 0.05
_EXIT_SECONDS = 0.15
_REAP_SECONDS = 1.0
_START_SECONDS = 5.0
_FIRST_PRIVATE_FD = 3
_WORKER = Path(__file__).with_name("posix_output_worker.py")


def _retry[R](operation: Callable[[], R], check: Callable[[], None]) -> R:
    while True:
        check()
        try:
            return operation()
        except TimeoutError:
            continue


def _private_descriptor(descriptor: int) -> int:
    """Keep live control descriptors out of a vacant standard stream slot."""
    if descriptor >= _FIRST_PRIVATE_FD:
        return descriptor
    try:
        return fcntl.fcntl(descriptor, fcntl.F_DUPFD_CLOEXEC, _FIRST_PRIVATE_FD)
    finally:
        os.close(descriptor)


def _private_socket(channel: socket.socket) -> socket.socket:
    if channel.fileno() >= _FIRST_PRIVATE_FD:
        return channel
    return socket.socket(fileno=_private_descriptor(channel.detach()))


class _Worker:
    def __init__(self) -> None:
        with ExitStack() as preparing:
            channel, worker_channel = socket.socketpair()
            preparing.callback(channel.close)
            preparing.callback(worker_channel.close)
            channel = _private_socket(channel)
            preparing.callback(channel.close)
            worker_channel = _private_socket(worker_channel)
            preparing.callback(worker_channel.close)
            watch, lifetime = os.pipe()
            try:
                watch = _private_descriptor(watch)
            except OSError:
                os.close(lifetime)
                raise
            preparing.callback(os.close, watch)
            lifetime = _private_descriptor(lifetime)
            preparing.callback(os.close, lifetime)
            channel.settimeout(_WAIT_SECONDS)
            child = subprocess.Popen(  # noqa: S603 Fixed interpreter and packaged worker.
                [
                    sys.executable,
                    "-I",
                    "-S",
                    str(_WORKER),
                    str(worker_channel.fileno()),
                    str(watch),
                    str(os.getpid()),
                ],
                pass_fds=(worker_channel.fileno(), watch),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            preparing.pop_all()
        worker_channel.close()
        os.close(watch)
        self.channel = channel
        self.lifetime = lifetime
        self.child = child

    def _expect(self, marker: bytes, check: Callable[[], None]) -> None:
        observed = _retry(lambda: self.channel.recv(1), check)
        check()
        if observed != marker:
            message = "The standalone output worker did not confirm delivery."
            raise OSError(message)

    def ready(self, check: Callable[[], None]) -> None:
        deadline = monotonic() + _START_SECONDS

        def within_startup() -> None:
            check()
            if monotonic() >= deadline:
                message = "The standalone output worker did not become ready."
                raise OSError(message)

        self._expect(READY, within_startup)

    def write(self, descriptor: int, data: Buffer, check: Callable[[], None]) -> int:
        body = memoryview(data).cast("B")
        # Transfer only the destination for this write. A saved worker never
        # keeps a second copy of either process output open between writes.
        rights = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", [descriptor]))]
        if _retry(lambda: self.channel.sendmsg([WRITE_REQUEST], rights), check) != 1:
            message = "The standalone output worker did not accept the destination."
            raise OSError(message)
        self._send(memoryview(body.nbytes.to_bytes(LENGTH_BYTES, "big")), check)
        self._send(body, check)
        self._expect(ACK, check)
        check()
        return body.nbytes

    def _send(self, data: memoryview, check: Callable[[], None]) -> None:
        offset = 0
        while offset < data.nbytes:
            part = data[offset:]
            sent = _retry(lambda part=part: self.channel.send(part), check)
            if sent == 0:
                message = "The standalone output worker stopped accepting bytes."
                raise OSError(message)
            offset += sent

    def close(self) -> None:
        # Either EOF tells an idle worker to stop. The independent lifetime
        # channel can also stop one currently blocked in a destination write.
        self.channel.close()
        os.close(self.lifetime)
        try:
            self.child.wait(timeout=_EXIT_SECONDS)
        except subprocess.TimeoutExpired:
            with suppress(ProcessLookupError):
                self.child.kill()
            try:
                self.child.wait(timeout=_REAP_SECONDS)
            except subprocess.TimeoutExpired as error:
                message = "The standalone output worker could not be reaped."
                raise OSError(message) from error


class OutputWriter:
    """Lazily reuse a worker until delivery fails or the invocation ends."""

    def __init__(self) -> None:
        self._worker: _Worker | None = None

    def write(self, descriptor: int, data: Buffer, check: Callable[[], None]) -> int:
        check()
        try:
            if self._worker is None:
                self._worker = _Worker()
                self._worker.ready(check)
            return self._worker.write(descriptor, data, check)
        except BaseException as stop:
            try:
                self.close()
            except OSError as cleanup:
                raise stop from cleanup
            raise

    def close(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.close()
