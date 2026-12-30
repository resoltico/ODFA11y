# SPDX-License-Identifier: AGPL-3.0-only
"""Locate and identify the external applications ODFA11y drives."""

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import IO

from odfa11y.errors import Remedy, RemedyAction, ToolFailure, ToolUnavailable
from odfa11y.tool_identity import ToolIdentity
from odfa11y.tool_timeout import Timeout

type Checkpoint = Callable[[], None]

MAX_OUTPUT_BYTES = 64 * 1024
READ_CHUNK_BYTES = 64 * 1024
READER_JOIN_SECONDS = 3
CLEANUP_SECONDS = 3
TREE_KILL_SECONDS = 1
WAIT_SLICE_SECONDS = 0.1
_PRODUCT_VERSION = r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}"
_JAVA_VERSION = r"[0-9]+(?:\.[0-9]+)*(?:_[0-9]+)?(?:-[A-Za-z0-9]+)?(?:\+[0-9]+)?(?:-[\w.-]+)?"
_VERSION_BANNERS = {
    "LibreOffice": re.compile(rf"LibreOffice[ \t]+({_PRODUCT_VERSION})(?:[ \t]+.*)?"),
    "veraPDF": re.compile(rf"veraPDF[ \t]+({_PRODUCT_VERSION})"),
    "Java": re.compile(rf'(?:java|openjdk)[ \t]+version[ \t]+"({_JAVA_VERSION})"(?:[ \t]+.*)?'),
}
_FILE_VERSION = re.compile(rf"ProductVersion: ({_PRODUCT_VERSION})")

# Windows reserves 0xffffffff milliseconds for an infinite wait.


@dataclass(frozen=True, slots=True)
class ToolRun:
    """Process status, captured output heads, and EOF observed before cleanup."""

    returncode: int
    stdout_bytes: bytes
    stderr: str
    stdout_truncated: bool
    stderr_truncated: bool
    stdout_eof: bool = True
    stderr_eof: bool = True

    @property
    def stdout(self) -> str:
        """Return diagnostic text; protocol consumers use the original stdout bytes."""
        return self.stdout_bytes.decode("utf-8", errors="replace")

    @property
    def truncated(self) -> bool:
        """Whether either stream was cut at the limit."""
        return self.stdout_truncated or self.stderr_truncated

    @property
    def streams_drained(self) -> bool:
        """Whether both readers reached EOF before forced cleanup."""
        return self.stdout_eof and self.stderr_eof


def run_bounded(
    command: list[str],
    *,
    timeout: float,
    max_output: int = MAX_OUTPUT_BYTES,
    env: Mapping[str, str] | None = None,
    checkpoint: Checkpoint | None = None,
) -> ToolRun:
    """Run a program with a time limit and bounded output capture.

    Capture each stream's first ``max_output`` bytes; drain and discard the rest. Timeout
    or interruption kills the process tree where supported; ``subprocess.TimeoutExpired``
    propagates after cleanup. With a cooperative checkpoint, the runner takes short
    waits against one deadline. Descendants holding pipes open get a bounded reader
    grace. An escaped descendant or blocked operating-system call can outlive it.

    Returns
    -------
    ToolRun
        The exit status and the captured heads of stdout and stderr.
    """
    timeout = Timeout(timeout)
    threads: list[threading.Thread] = []
    if checkpoint is not None:
        checkpoint()
    process = subprocess.Popen(  # noqa: S603  Arguments select a local tool without a shell.
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=os.name != "nt",
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )
    try:
        if checkpoint is not None:
            checkpoint()
        captured = [_Capture(process.stdout, max_output), _Capture(process.stderr, max_output)]
        for capture in captured:
            thread = threading.Thread(target=capture.drain, daemon=True)
            threads.append(thread)
            thread.start()
        _wait(process, timeout, checkpoint)
        joined = _join(threads, time.monotonic() + READER_JOIN_SECONDS, checkpoint)
        stdout_eof, stderr_eof = (stream.eof for stream in captured)
    except BaseException as stop:
        try:
            _cleanup(process, threads)
        except ToolFailure as error:
            # Teardown must not replace the initiating timeout, interruption, or refusal.
            raise stop from error
        raise
    if not joined:
        _cleanup(process, threads)
    if checkpoint is not None:
        checkpoint()
    return ToolRun(
        process.returncode,
        bytes(captured[0]._head),
        captured[1].text(),
        captured[0].truncated,
        captured[1].truncated,
        stdout_eof=stdout_eof,
        stderr_eof=stderr_eof,
    )


def _wait(process: subprocess.Popen[bytes], timeout: float, checkpoint: Checkpoint | None) -> None:
    if checkpoint is None:
        process.wait(timeout=timeout)
        return
    deadline = time.monotonic() + timeout
    while True:
        # A request already observed at this checkpoint takes precedence over the deadline.
        checkpoint()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        try:
            process.wait(timeout=min(remaining, WAIT_SLICE_SECONDS))
        except subprocess.TimeoutExpired:
            continue
        return


def _join(
    threads: list[threading.Thread], deadline: float, checkpoint: Checkpoint | None = None
) -> bool:
    for thread in threads:
        while thread.is_alive():
            if checkpoint is not None:
                checkpoint()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            thread.join(min(remaining, WAIT_SLICE_SECONDS) if checkpoint is not None else remaining)
    return True


def _cleanup(process: subprocess.Popen[bytes], threads: list[threading.Thread]) -> None:
    deadline = time.monotonic() + CLEANUP_SECONDS
    try:
        try:
            _kill_tree(process, deadline)
        finally:
            try:
                process.wait(timeout=max(deadline - time.monotonic(), 0))
            finally:
                if _join(threads, deadline):
                    for stream in (process.stdout, process.stderr):
                        if stream is not None:
                            stream.close()
    except (OSError, subprocess.TimeoutExpired) as error:
        message = "Native process cleanup did not complete."
        raise ToolFailure(message) from error


class _Capture:
    def __init__(self, stream: IO[bytes] | None, limit: int) -> None:
        self._stream = stream
        self._limit = limit
        self._head = bytearray()
        self.truncated = False
        self.eof = False

    def drain(self) -> None:
        stream = self._stream
        if stream is None:
            return
        try:
            while chunk := stream.read(READ_CHUNK_BYTES):
                room = self._limit - len(self._head)
                self._head += chunk[: max(room, 0)]
                self.truncated = self.truncated or len(chunk) > room
            self.eof = True
        except OSError, ValueError:
            return  # the pipe broke under us
        finally:
            stream.close()

    def text(self) -> str:
        return self._head.decode("utf-8", errors="replace")


def _kill_tree(process: subprocess.Popen[bytes], deadline: float) -> None:
    if os.name == "nt":
        try:
            subprocess.run(  # noqa: S603  Arguments select a local tool without a shell.
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],  # noqa: S607  System tool is resolved through PATH.
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=max(0, min(deadline - time.monotonic(), TREE_KILL_SECONDS)),
                check=False,
            )
        finally:
            process.kill()
    else:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()


def bind_runner(
    runner: Callable[..., ToolRun], checkpoint: Checkpoint | None
) -> Callable[..., ToolRun]:
    """Bind the shared runner without changing an ordinary call's argument shape."""
    return runner if checkpoint is None else partial(runner, checkpoint=checkpoint)


def find_executable(
    requested: str | Path | None,
    candidates: tuple[str, ...],
    *,
    checkpoint: Checkpoint | None = None,
) -> str:
    """Resolve an explicit path or program name, or search the candidate names on PATH.

    Returns
    -------
    str
        The executable's path.

    Raises
    ------
    ToolUnavailable
        The requested executable, or every candidate, cannot be found.
    """
    if checkpoint is not None:
        checkpoint()
    resolved = _find_executable(requested, candidates)
    if checkpoint is not None:
        checkpoint()
    return resolved


def _find_executable(requested: str | Path | None, candidates: tuple[str, ...]) -> str:
    if requested is not None:
        command = str(requested)
        if path := _explicit_path(requested):
            if path.is_file():
                if not os.access(path, os.X_OK):
                    msg = f"Not executable: {requested}"
                    raise ToolUnavailable(
                        msg, remedy=Remedy(RemedyAction.INSTALL_TOOL, candidates[0])
                    )
                return str(path)
            command = str(path)
        choices = (command,)
    else:
        choices = candidates
    for candidate in choices:
        resolved = shutil.which(candidate)
        if resolved:
            return str(Path(resolved).absolute())
    msg = (
        f"Executable not found: {requested}"
        if requested is not None
        else f"None of {', '.join(candidates)} was found on PATH."
    )
    raise ToolUnavailable(msg, remedy=Remedy(RemedyAction.INSTALL_TOOL, candidates[0]))


def _explicit_path(value: str | Path) -> Path | None:
    path = Path(value)
    if isinstance(value, Path) or path.drive:
        return path.absolute()
    # Inspect the original spelling, since pathlib drops a leading "./".
    if any(separator in value for separator in (os.sep, os.altsep) if separator):
        return path.absolute()
    return None


def identify(
    name: str,
    executable: str,
    version_args: tuple[str, ...],
    *,
    timeout: float = Timeout.DEFAULT,
    runner: Callable[..., ToolRun] = run_bounded,
    env: Mapping[str, str] | None = None,
    checkpoint: Checkpoint | None = None,
) -> ToolIdentity:
    """Ask an application for its version; failure yields ``unknown`` rather than an error.

    Returns
    -------
    ToolIdentity
        The reported version number, or ``unknown`` when it cannot be determined.
    """
    pattern = _VERSION_BANNERS.get(name)
    if pattern is None:
        return ToolIdentity(name, "unknown")
    completed = _version_probe([executable, *version_args], timeout, runner, env, checkpoint)
    if completed is None:
        return ToolIdentity(name, "unknown")
    return _identified_version(name, pattern, completed.stdout, completed.stderr)


def identify_by_file_version(
    name: str,
    executable: str,
    *,
    timeout: float = Timeout.DEFAULT,
    runner: Callable[..., ToolRun] = run_bounded,
    env: Mapping[str, str] | None = None,
    checkpoint: Checkpoint | None = None,
) -> ToolIdentity:
    """Read an executable's product version from its file metadata, without running it.

    LibreOffice's Windows ``--version`` starts a session without returning.

    Returns
    -------
    ToolIdentity
        The product version, or ``unknown`` when it cannot be read.
    """
    quoted = executable.replace("'", "''")
    script = (
        f"$item = Get-Item -LiteralPath '{quoted}' -ErrorAction Stop; "
        "$version = $item.VersionInfo.ProductVersion; "
        "[Console]::WriteLine('ProductVersion: ' + $version)"
    )
    command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    completed = _version_probe(command, timeout, runner, env, checkpoint)
    if completed is None:
        return ToolIdentity(name, "unknown")
    return _identified_version(name, _FILE_VERSION, completed.stdout)


def _version_probe(
    command: list[str],
    timeout: float,
    runner: Callable[..., ToolRun],
    env: Mapping[str, str] | None,
    checkpoint: Checkpoint | None,
) -> ToolRun | None:
    if runner is run_bounded:
        runner = bind_runner(runner, checkpoint)
    if checkpoint is not None:
        checkpoint()
    try:
        completed = runner(command, timeout=Timeout(timeout), env=env)
    except OSError, subprocess.TimeoutExpired:
        return None
    if checkpoint is not None:
        checkpoint()
    if completed.returncode != 0 or completed.truncated or not completed.streams_drained:
        return None
    return completed


def _identified_version(name: str, pattern: re.Pattern[str], *streams: str) -> ToolIdentity:
    versions = {
        field[1]
        for stream in streams
        for line in stream.splitlines()
        if (field := pattern.fullmatch(line.strip())) is not None
    }
    return ToolIdentity(name, versions.pop() if len(versions) == 1 else "unknown")


def identify_running_or_by_file(
    name: str,
    executable: str,
    version_args: tuple[str, ...],
    *,
    runner: Callable[..., ToolRun] = run_bounded,
    timeout: float = Timeout.DEFAULT,
    env: Mapping[str, str] | None = None,
    checkpoint: Checkpoint | None = None,
) -> ToolIdentity:
    """Identify via runtime version, or Windows file metadata.

    Returns
    -------
    ToolIdentity
        The reported version, or ``unknown`` on failure.
    """
    if sys.platform == "win32":
        return identify_by_file_version(
            name, executable, runner=runner, timeout=timeout, env=env, checkpoint=checkpoint
        )
    return identify(
        name,
        executable,
        version_args,
        timeout=timeout,
        runner=runner,
        env=env,
        checkpoint=checkpoint,
    )
