# SPDX-License-Identifier: AGPL-3.0-only
"""Isolate blocking writes to inherited POSIX pipes, sockets and terminals."""

import subprocess
from collections.abc import Buffer, Callable
from contextlib import suppress

_WAIT_SECONDS = 0.05
_REAP_SECONDS = 1.0


def write_blocking(descriptor: int, data: Buffer, check: Callable[[], None]) -> int:
    """Deliver one byte sequence through an owned, separately reapable child."""
    # Do not toggle O_NONBLOCK on the inherited sink. The child alone can block
    # there. communicate() writes to a private, single-writer pipe using a
    # readiness check and at most PIPE_BUF bytes per write.
    payload = bytes(data)
    check()
    child = subprocess.Popen(
        ["/bin/cat"],
        stdin=subprocess.PIPE,
        bufsize=0,
        stdout=descriptor,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        submitted = False
        while True:
            check()
            try:
                child.communicate(None if submitted else payload, timeout=_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                submitted = True
                continue
            check()
            if child.returncode != 0:
                message = "The standalone output writer did not finish delivering bytes."
                raise OSError(message)
            return len(payload)
    finally:
        if child.poll() is None:
            with suppress(ProcessLookupError):
                child.kill()
            try:
                child.wait(timeout=_REAP_SECONDS)
            except subprocess.TimeoutExpired as error:
                message = "The standalone output writer could not be reaped."
                raise OSError(message) from error
        if child.stdin is not None:
            child.stdin.close()
