# SPDX-License-Identifier: AGPL-3.0-only
"""Write to one passed POSIX output descriptor at a time for the standalone CLI."""

import os
import select
import signal
import socket
import stat
import sys
from array import array
from contextlib import suppress
from threading import Event, Thread

READY = b"R"
WRITE_REQUEST = b"W"
ACK = b"K"
LENGTH_BYTES = 8
_FD_BYTES = array("i").itemsize
_CHUNK_BYTES = 64 * 1024
_WRITE_SLICE_BYTES = 4096
_POSIX_MIN_PIPE_BUF = 512


class _ProtocolError(Exception):
    """The private writer channel closed early or sent an invalid request."""


def _check_parent(expected: int) -> None:
    if os.getppid() != expected:
        raise _ProtocolError


def _watch_parent(lifeline: int, armed: Event) -> None:
    # Only the parent owns a write end. EOF stops even a blocked destination
    # write. Releasing the destination and killing the parent concurrently can
    # still let an OS write already in progress accept some bytes.
    armed.set()
    try:
        os.read(lifeline, 1)
    finally:
        os._exit(1)


def _receive_descriptor(channel: socket.socket) -> int | None:
    marker, ancillary, flags, _ = channel.recvmsg(1, socket.CMSG_SPACE(_FD_BYTES))
    if not marker and not ancillary:
        return None

    descriptors = array("i")
    valid = marker == WRITE_REQUEST and not (flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC))
    for level, kind, value in ancillary:
        if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
            length = len(value) - len(value) % _FD_BYTES
            descriptors.frombytes(value[:length])
            valid = valid and length == len(value)
        else:
            valid = False
    if valid and len(ancillary) == len(descriptors) == 1:
        return descriptors[0]
    for descriptor in descriptors:
        with suppress(OSError):
            os.close(descriptor)
    raise _ProtocolError


def _receive_length(channel: socket.socket) -> int:
    header = bytearray()
    while len(header) < LENGTH_BYTES:
        data = channel.recv(LENGTH_BYTES - len(header))
        if not data:
            raise _ProtocolError
        header.extend(data)
    return int.from_bytes(header, "big")


def _write_quantum(descriptor: int) -> int:
    if not stat.S_ISFIFO(os.fstat(descriptor).st_mode):
        return _WRITE_SLICE_BYTES
    with suppress(OSError, ValueError):
        bound = os.fpathconf(descriptor, "PC_PIPE_BUF")
        if bound > 0:
            return min(bound, _WRITE_SLICE_BYTES)
    return _POSIX_MIN_PIPE_BUF


def _write_request(channel: socket.socket, descriptor: int, expected_parent: int) -> None:
    left = _receive_length(channel)
    output = select.poll()
    output.register(descriptor, select.POLLOUT)
    quantum = _write_quantum(descriptor)
    while left:
        data = channel.recv(min(left, _CHUNK_BYTES))
        if not data:
            raise _ProtocolError
        view = memoryview(data)
        while view:
            # Wait in a syscall that cannot advance output while the job is
            # stopped. Use the FIFO capacity quantum for readiness, which
            # is not a reservation against another writer.
            output.poll()
            _check_parent(expected_parent)
            written = os.write(descriptor, view[:quantum])
            if not written:
                raise _ProtocolError
            view = view[written:]
        left -= len(data)


def _serve(channel_fd: int, lifeline: int, expected_parent: int) -> None:
    _check_parent(expected_parent)
    armed = Event()
    Thread(target=_watch_parent, args=(lifeline, armed), daemon=True).start()
    armed.wait()
    with socket.socket(fileno=channel_fd) as channel:
        _check_parent(expected_parent)
        channel.sendall(READY)
        while (descriptor := _receive_descriptor(channel)) is not None:
            try:
                _check_parent(expected_parent)
                _write_request(channel, descriptor, expected_parent)
            finally:
                os.close(descriptor)
            _check_parent(expected_parent)
            channel.sendall(ACK)


def main() -> int:
    """Acknowledge delivered requests and exit on transport failure."""
    # Stay in the invoking job for kernel stop/continue. SIGINT and SIGTERM
    # belong to the CLI, which records the stop and reaps this worker.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        socket_fd, lifeline, parent = map(int, sys.argv[1:])
        _serve(socket_fd, lifeline, parent)
    except OSError, ValueError, _ProtocolError:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
