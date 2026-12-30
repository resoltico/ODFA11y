# SPDX-License-Identifier: AGPL-3.0-only
"""Cancellable synchronous writes to Windows process-owned pipes."""

import ctypes
import os
import sys
from collections.abc import Buffer, Callable
from ctypes import wintypes
from functools import cache
from threading import Event, Thread
from time import monotonic

_WAIT_TICK = 0.025
_CANCEL_GRACE = 0.25
_THREAD_TERMINATE_ACCESS = 1


@cache
def _kernel() -> ctypes.CDLL:
    if sys.platform != "win32":
        message = "Windows pipe I/O is unavailable on this platform."
        raise OSError(message)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenThread.restype = wintypes.HANDLE
    kernel.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
    kernel.CancelSynchronousIo.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _cancel_io(kernel: ctypes.CDLL, handle: int, worker: Thread) -> None:
    deadline = monotonic() + _CANCEL_GRACE
    while worker.is_alive():
        left = deadline - monotonic()
        if left <= 0:
            break
        # A previous call may have found no pending I/O just before the write.
        kernel.CancelSynchronousIo(handle)
        worker.join(min(left, _WAIT_TICK))


def _wait_for_write(
    kernel: ctypes.CDLL, handle: int, worker: Thread, checkpoint: Callable[[], None]
) -> None:
    try:
        while worker.is_alive():
            worker.join(_WAIT_TICK)
            if worker.is_alive():
                checkpoint()
    except Exception, KeyboardInterrupt:
        _cancel_io(kernel, handle, worker)
        raise


def write_pipe(descriptor: int, data: Buffer, checkpoint: Callable[[], None]) -> int:
    """Wait for one raw pipe write, cancelling that thread's I/O on interruption."""
    checkpoint()
    payload = bytes(memoryview(data))
    kernel = _kernel()
    private_descriptor = os.dup(descriptor)
    start = Event()
    allowed = False
    result: list[int | OSError] = []

    def send() -> None:
        try:
            start.wait()
            if allowed:
                result.append(os.write(private_descriptor, payload))
        except OSError as error:
            result.append(error)
        finally:
            os.close(private_descriptor)

    # The worker owns just a private descriptor and encoded bytes. A broken
    # driver that ignores cancellation cannot hold a Python stream or its lock.
    worker = Thread(target=send, daemon=True)
    try:
        worker.start()
    except Exception, KeyboardInterrupt:
        if worker.ident is None:
            os.close(private_descriptor)
        else:
            start.set()
            worker.join(_CANCEL_GRACE)
        raise
    handle = None
    try:
        handle = kernel.OpenThread(_THREAD_TERMINATE_ACCESS, False, worker.native_id)
        if not handle:
            message = "Could not acquire the Windows pipe writer thread."
            raise OSError(message)
        checkpoint()
        allowed = True
        start.set()
        _wait_for_write(kernel, handle, worker, checkpoint)
        (outcome,) = result
        if isinstance(outcome, OSError):
            raise outcome
        return outcome
    finally:
        if not allowed:
            start.set()
            worker.join(_CANCEL_GRACE)
        if handle:
            kernel.CloseHandle(handle)
