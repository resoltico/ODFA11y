# SPDX-License-Identifier: AGPL-3.0-only
"""Real CLI termination unwinds a running tool and its process group."""

import contextlib
import io
import json
import multiprocessing
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
lazy from multiprocessing.synchronize import Event

import pytest

from odfa11y.cli import console_main, main
from tests.fixtures.schema import assert_cli_schema
from tests.fixtures.writer import make_minimal_odt


def cli_export(source: str, output: str, executable: str) -> None:
    sys.argv = ["odfa11y", "export", source, output, "--soffice", executable]
    sys.exit(console_main())


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows forced termination is a separate platform contract"
)
@pytest.mark.parametrize("interrupt", [signal.SIGTERM, signal.SIGINT])
def test_cli_cleans_active_export_tool(tmp_path: Path, interrupt: int) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    marker = tmp_path / "pid"
    executable = tmp_path / "soffice"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import os,sys,time\n"
        "if '--version' in sys.argv:\n"
        " print('LibreOffice 26.8.0.3'); sys.exit(0)\n"
        f"open({str(marker)!r}, 'w').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    executable.chmod(0o700)
    context = multiprocessing.get_context("spawn")
    child = context.Process(
        target=cli_export, args=(str(source), str(tmp_path / "out.pdf"), str(executable))
    )
    child.start()
    try:
        deadline = time.monotonic() + 20
        while not marker.exists() and time.monotonic() < deadline:
            threading.Event().wait(0.05)
        assert marker.exists()
        pid = int(marker.read_text())
        assert child.pid is not None
        os.kill(child.pid, interrupt)
        child.join(20)
        assert child.exitcode == 3
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert not (tmp_path / "out.pdf").exists()
    finally:
        if child.is_alive():
            child.kill()
            child.join(20)
        child.close()


def _embedded_copy(directory: str, ready: Event, threaded: bool) -> None:
    output = Path(directory) / "example.fodt"
    observed_signals = []

    def host_handler(signum, _frame) -> None:
        observed_signals.append(signum)

    class CallerOutput(io.StringIO):
        def write(self, text: str) -> int:
            ready.set()
            until = time.monotonic() + 10
            while not observed_signals and time.monotonic() < until:
                time.sleep(0.01)
            return super().write(text)

    stdout, stderr = CallerOutput(), io.StringIO()
    arguments = ["--json", "example", "copy", str(output)]
    previous = signal.signal(signal.SIGTERM, host_handler)
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            if threaded:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    code = pool.submit(main, arguments).result()
            else:
                code = main(arguments)
        result = {
            "exit": code,
            "signals": observed_signals,
            "host_handler_active": signal.getsignal(signal.SIGTERM) is host_handler,
            "stdout": stdout.getvalue(),
            "stderr": stderr.getvalue(),
        }
        (output.parent / "result.json").write_text(json.dumps(result), encoding="utf-8")
    finally:
        signal.signal(signal.SIGTERM, previous)
    sys.exit(code)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX delivery to a host SIGTERM handler")
@pytest.mark.parametrize("threaded", [False, True])
def test_embedded_cli_preserves_host_sigterm_during_delivery(
    tmp_path: Path, threaded: bool
) -> None:
    context = multiprocessing.get_context("spawn")
    ready = context.Event()
    child = context.Process(target=_embedded_copy, args=(str(tmp_path), ready, threaded))
    child.start()
    try:
        assert ready.wait(20), "embedded CLI did not reach its caller-owned stdout"
        output = tmp_path / "example.fodt"
        expected = output.read_bytes()
        assert expected.startswith(b"<?xml")
        assert child.pid is not None
        os.kill(child.pid, signal.SIGTERM)
        child.join(20)
        assert not child.is_alive()
        result = json.loads((tmp_path / "result.json").read_bytes())
        assert result["signals"] == [signal.SIGTERM]
        assert result["host_handler_active"]
        assert child.exitcode == result["exit"] == 0
        assert not result["stderr"]
        frame = assert_cli_schema(result["stdout"])
        assert frame["command"] == "example copy"
        assert frame["outcome_kind"] == "passed"
        assert frame["publications"] == {"output": "committed"}
        assert output.read_bytes() == expected
    finally:
        if child.is_alive():
            child.kill()
            child.join(20)
        child.close()
