# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded tool execution: limited output, timeouts, and no process left behind."""

import multiprocessing
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import cast
lazy from collections.abc import Callable
lazy from multiprocessing.synchronize import Event

import pytest

from odfa11y.cli import console_main
from odfa11y.native import process
from odfa11y.native.process import ToolRun, identify, run_bounded

PYTHON = sys.executable


def test_output_is_captured_only_up_to_the_limit_and_the_rest_is_drained() -> None:
    program = "import sys; sys.stdout.write('x' * 1_000_000); sys.stderr.write('e' * 10)"
    run = run_bounded([PYTHON, "-c", program], timeout=30, max_output=1000)
    assert run.returncode == 0
    assert run.stdout == "x" * 1000
    assert run.stderr == "e" * 10
    assert run.truncated


def test_output_that_exactly_fits_is_not_marked_truncated() -> None:
    program = "import sys; sys.stdout.write('hello')"
    fits = run_bounded([PYTHON, "-c", program], timeout=30, max_output=5)
    assert (fits.stdout, fits.truncated) == ("hello", False)
    assert fits.streams_drained
    cut = run_bounded([PYTHON, "-c", program], timeout=30, max_output=4)
    assert (cut.stdout, cut.truncated) == ("hell", True)


def test_the_exit_status_is_reported() -> None:
    assert run_bounded([PYTHON, "-c", "raise SystemExit(7)"], timeout=30).returncode == 7


def test_a_program_that_outlives_its_time_limit_is_killed() -> None:
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_bounded([PYTHON, "-c", "import time; time.sleep(60)"], timeout=0.5)
    assert time.monotonic() - started < 30


@pytest.mark.skipif(sys.platform == "win32", reason="checks interruption of a POSIX tool")
def test_interruption_during_reader_setup_reaps_the_tool(monkeypatch) -> None:
    launch = subprocess.Popen
    children = []

    def remember(*args, **kwargs):
        child = launch(*args, **kwargs)
        children.append(child)
        return child

    def interrupt(_thread):
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "Popen", remember)
    monkeypatch.setattr(threading.Thread, "start", interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            run_bounded([PYTHON, "-c", "import time; time.sleep(60)"], timeout=30)
        [child] = children
        assert child.returncode is not None
        assert child.stdout is not None
        assert child.stdout.closed
        assert child.stderr is not None
        assert child.stderr.closed
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()


@pytest.mark.skipif(sys.platform == "win32", reason="checks the POSIX process group")
def test_a_timeout_kills_children_the_program_started(tmp_path: Path) -> None:
    marker = tmp_path / "child.pid"
    program = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(marker)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        run_bounded([PYTHON, "-c", program], timeout=2)
    pid = int(marker.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("the grandchild process survived the timeout")


def test_identify_reports_unknown_for_a_missing_tool_and_for_silence() -> None:
    assert identify("LibreOffice", "/definitely/not/here", ("--version",)).version == "unknown"
    silent = identify("LibreOffice", PYTHON, ("-c", "pass"))
    assert silent.version == "unknown"


@pytest.mark.parametrize(
    ("name", "banner", "version", "stream"),
    [
        ("LibreOffice", "LibreOffice 26.8.4.1 build-id", "26.8.4.1", "stdout"),
        ("veraPDF", "veraPDF 1.30.4", "1.30.4", "stdout"),
        ("Java", 'openjdk version "21.0.13.1" 2026-11-17', "21.0.13.1", "stderr"),
        ("Java", 'java version "26" 2026-03-17', "26", "stderr"),
        ("Java", 'java version "1.8.0_402"', "1.8.0_402", "stderr"),
    ],
)
def test_native_version_fields_ignore_unrelated_numbers(
    name: str, banner: str, version: str, stream: str
) -> None:
    program = (
        "import sys; print('Local launcher build 2.4.1'); "
        f"print({banner!r}, file=sys.{stream}); "
        "print('Build date: 2026-10-12', file=sys.stderr)"
    )
    assert identify(name, PYTHON, ("-c", program)).version == version


@pytest.mark.parametrize(
    ("name", "program"),
    [
        ("LibreOffice", "print('veraPDF 1.30.4')"),
        ("LibreOffice", "print('LibreOffice 26.8.4.1.'); print('Local build 2.4.1')"),
        ("LibreOffice", "print('LibreOffice 26.8.4.1'); raise SystemExit(19)"),
        ("veraPDF", "print('veraPDF 1.30.4'); raise SystemExit(19)"),
        ("Java", "print('openjdk version \"26.0.1\"'); raise SystemExit(19)"),
        (
            "LibreOffice",
            "import sys; print('LibreOffice 26.8.4.1'); "
            "print('LibreOffice 26.8.5.1', file=sys.stderr)",
        ),
        ("veraPDF", "print('veraPDF 1.30.4'); print('veraPDF 1.30.5')"),
        ("veraPDF", "print('veraPDF 1.30.4'); print('x' * 70_000)"),
        ("veraPDF", "import sys; print('veraPDF 1.30.4'); print('x' * 70_000, file=sys.stderr)"),
    ],
)
def test_runtime_version_refuses_failed_truncated_or_ambiguous_evidence(
    name: str, program: str
) -> None:
    assert identify(name, PYTHON, ("-c", program)).version == "unknown"


def test_version_timeout_remains_unknown() -> None:
    def expired(command, *, timeout, env):
        raise subprocess.TimeoutExpired(command, timeout)

    assert identify("veraPDF", PYTHON, ("--version",), runner=expired).version == "unknown"


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX shell and sessions")
@pytest.mark.parametrize(
    ("redirect", "stdout_eof", "stderr_eof"),
    [("2>/dev/null", False, True), (">/dev/null", True, False)],
)
def test_inherited_pipe_remains_incomplete_even_after_cleanup(
    redirect: str, stdout_eof: bool, stderr_eof: bool
) -> None:
    started = time.monotonic()
    run = run_bounded(["sh", "-c", f"sleep 20 {redirect} & echo hi; echo diag >&2"], timeout=30)
    assert run.returncode == 0
    assert run.stdout == "hi\n"
    assert run.stderr == "diag\n"
    assert (run.stdout_eof, run.stderr_eof) == (stdout_eof, stderr_eof)
    assert not run.truncated
    assert not run.streams_drained
    assert time.monotonic() - started < 15


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX shell and sessions")
def test_the_time_limit_holds_even_when_a_descendant_escapes_the_process_group() -> None:
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_bounded(["sh", "-c", "setsid sleep 20 & sleep 30"], timeout=1)
    assert time.monotonic() - started < 15


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX signals")
def test_an_interruption_kills_the_tool_instead_of_orphaning_it(tmp_path: Path) -> None:
    marker = tmp_path / "pid"
    program = (
        "import os, signal, sys\n"
        "from odfa11y.native.process import run_bounded\n"
        "signal.signal(signal.SIGALRM, lambda *_: os.kill(os.getpid(), signal.SIGINT))\n"
        "signal.alarm(1)\n"
        f"run_bounded(['sh', '-c', 'echo $$ > {marker}; exec sleep 25'], timeout=60)\n"
    )
    child = subprocess.run(
        [PYTHON, "-c", program], capture_output=True, text=True, timeout=30, check=False
    )
    assert child.returncode != 0
    pid = int(marker.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    pytest.fail("the tool survived the interruption")


def test_windows_identification_reads_the_file_version_instead_of_running_the_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []
    probe_environment = {"LANG": "en_US.UTF-8"}

    def fake(command: list[str], *, timeout: float, env=None) -> ToolRun:
        seen.append(command)
        assert timeout > 0
        assert env == probe_environment
        return ToolRun(
            0,
            b"Launcher 2.4.1\r\nProductVersion: 26.2.6.2\r\n",
            "",
            stdout_truncated=False,
            stderr_truncated=False,
        )

    monkeypatch.setattr(sys, "platform", "win32")
    identity = process.identify_running_or_by_file(
        "LibreOffice",
        "C:\\Program Files\\O'Neil\\soffice.exe",
        ("--version",),
        runner=fake,
        env=probe_environment,
    )
    assert identity.version == "26.2.6.2"
    assert len(seen) == 1
    assert seen[0][0] == "powershell"
    assert "O''Neil" in seen[0][-1]  # a quote in the path cannot end the literal
    assert "--version" not in " ".join(seen[0])


@pytest.mark.parametrize(
    "probe",
    [
        ToolRun(19, b"ProductVersion: 26.8.4.1\n", "", False, False),
        ToolRun(0, b"ProductVersion: 26.8.4.1\n", "", True, False),
        ToolRun(0, b"ProductVersion: 26.8.4.1\n", "", False, True),
        ToolRun(0, b"ProductVersion: 26.8.4.1\n", "", False, False, stdout_eof=False),
        ToolRun(0, b"ProductVersion: 26.8.4.1\n", "", False, False, stderr_eof=False),
        ToolRun(0, b"Version query build 2.4.1\n", "ProductVersion: 26.8.4.1", False, False),
        ToolRun(0, b"ProductVersion: 26.8.4.1\nProductVersion: 26.8.5.1\n", "", False, False),
    ],
)
def test_windows_file_version_requires_an_intact_authoritative_field(probe: ToolRun) -> None:
    identity = process.identify_by_file_version(
        "LibreOffice", "C:\\soffice.exe", runner=lambda *_args, **_kwargs: probe
    )
    assert identity.version == "unknown"


def _native_command(
    paths: tuple[str, str], tool: str, marker: str, ready: Event, mode: str
) -> None:
    source, output = paths
    target_name = Path(source).name if mode == "standalone" else "source.odt"
    patch = pytest.MonkeyPatch()

    def observe[**P](
        factory: Callable[P, subprocess.Popen[bytes]],
    ) -> Callable[P, subprocess.Popen[bytes]]:
        def start(*args: P.args, **kwargs: P.kwargs) -> subprocess.Popen[bytes]:
            process = factory(*args, **kwargs)
            command = cast("list[str]", args[0])
            original_wait = process.wait
            announced = False

            def wait(timeout: float | None = None) -> int:
                nonlocal announced
                # Polling and timed cleanup must not reenter readiness, even if its first
                # signal-facing callback was interrupted.
                if (
                    not announced
                    and timeout is not None
                    and "--convert-to" in command
                    and Path(command[-1]).name == target_name
                ):
                    announced = True
                    Path(marker).write_text(str(process.pid), encoding="utf-8")
                    ready.set()
                return original_wait(timeout)

            patch.setattr(process, "wait", wait)
            return process

        return start

    patch.setattr(process.subprocess, "Popen", observe(process.subprocess.Popen))
    arguments = (
        ["export", source, output, "--soffice", tool]
        if mode == "standalone"
        else ["batch", "run", source, "--output-dir", output, "--soffice", tool]
    )
    patch.setattr(sys, "argv", ["odfa11y", *arguments])
    try:
        sys.exit(console_main())
    finally:
        patch.undo()


def test_interrupted_native_readiness_does_not_reenter_the_event_during_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform == "win32":
        pytest.skip("checks the POSIX process group")
    ready = multiprocessing.get_context("spawn").Event()
    marker = tmp_path / "native.pid"
    announcements = 0

    def interrupt_readiness() -> None:
        nonlocal announcements
        announcements += 1
        assert announcements == 1, "cleanup must not reenter an interrupted readiness event"
        raise KeyboardInterrupt

    def export() -> int:
        with pytest.raises(KeyboardInterrupt):
            run_bounded(
                [
                    PYTHON,
                    "-c",
                    "import time; time.sleep(60)",
                    "--convert-to",
                    "/second-input/source",
                ],
                timeout=30,
            )
        return 3

    monkeypatch.setattr(ready, "set", interrupt_readiness)
    monkeypatch.setattr(sys.modules[__name__], "console_main", export)
    with pytest.raises(SystemExit) as stopped:
        _native_command(("source", "output"), PYTHON, str(marker), ready, "standalone")
    assert stopped.value.code == 3
    assert announcements == 1
    with pytest.raises(ProcessLookupError):
        os.killpg(int(marker.read_text()), 0)
