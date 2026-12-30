# SPDX-License-Identifier: AGPL-3.0-only
"""Cooperative native waits preserve typed cancellation and reap owned processes."""

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import cast

import pytest

from odfa11y import api
from odfa11y.budget import Budget
from odfa11y.native import process
from odfa11y.native.process import run_bounded


def test_a_pending_request_refuses_to_launch_a_child(monkeypatch: pytest.MonkeyPatch) -> None:
    request = api.CancelRequest()
    request.request()

    def unexpected_spawn(*_args, **_kwargs):
        pytest.fail("A proactively cancelled invocation must not spawn a child.")

    monkeypatch.setattr(subprocess, "Popen", unexpected_spawn)
    with pytest.raises(api.Cancelled):
        run_bounded([sys.executable, "-c", "pass"], timeout=20, checkpoint=request.check)


@pytest.mark.parametrize("cleanup_fault", [False, True])
def test_request_at_handle_acquisition_reaps_and_closes_capture(
    monkeypatch: pytest.MonkeyPatch, cleanup_fault: bool
) -> None:
    request = api.CancelRequest()
    launch = subprocess.Popen
    children = []

    def request_after_spawn(*args, **kwargs):
        child = launch(*args, **kwargs)
        # Windows taskkill may be launched after the native child was acquired.
        if not children:
            children.append(child)
            request.request()
        return child

    monkeypatch.setattr(subprocess, "Popen", request_after_spawn)
    kill_tree = process._kill_tree

    def kill_then_report_error(child, deadline):
        kill_tree(child, deadline)
        message = "Controlled native teardown error."
        raise OSError(message)

    if cleanup_fault:
        monkeypatch.setattr(process, "_kill_tree", kill_then_report_error)
    with pytest.raises(api.Cancelled) as stopped:
        run_bounded(
            [sys.executable, "-c", "import time; time.sleep(20)"],
            timeout=30,
            checkpoint=request.check,
        )
    [child] = children
    assert child.returncode is not None
    assert child.stdout is not None
    assert child.stdout.closed
    assert child.stderr is not None
    assert child.stderr.closed
    assert request.observed
    if cleanup_fault:
        assert isinstance(stopped.value.__cause__, api.ToolFailure)
        assert "cleanup" in str(stopped.value.__cause__)


def test_bound_version_probe_preserves_cancellation_instead_of_unknown(
    tmp_path: Path,
) -> None:
    ready = tmp_path / "ready"
    program = f"import pathlib,time; pathlib.Path({str(ready)!r}).touch(); time.sleep(20)"
    request = api.CancelRequest()

    def check() -> None:
        if ready.is_file():
            request.request()
        request.check()

    operations = api.NativeTools().bind(check)
    start = time.monotonic()
    with pytest.raises(api.Cancelled):
        operations.identify_validator("veraPDF", sys.executable, ("-c", program), timeout=30)
    assert time.monotonic() - start < 5
    assert request.observed


def test_cooperative_wait_still_reports_a_real_native_timeout() -> None:
    request = api.CancelRequest()
    with pytest.raises(subprocess.TimeoutExpired) as expired:
        run_bounded(
            [sys.executable, "-c", "import time; time.sleep(20)"],
            timeout=0.25,
            checkpoint=request.check,
        )
    assert expired.value.timeout == 0.25
    assert not request.observed


def test_bound_injected_discovery_uses_the_existing_signature() -> None:
    request = api.CancelRequest()

    def locate(requested: str | Path | None) -> str:
        assert requested == "injected"
        request.request()
        return "observed"

    operations = api.NativeTools(locate=locate)
    assert operations.bind(None) is operations
    with pytest.raises(api.Cancelled):
        api.Tools(soffice="injected").resolve(
            libreoffice=True, native_tools=operations, budget=Budget(checkpoint=request.check)
        )


@pytest.mark.skipif(os.name == "nt", reason="checks an owned POSIX process group and pipe")
def test_reader_grace_observes_cancellation_after_parent_has_exited(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = api.CancelRequest()
    marker = tmp_path / "pid"
    program = (
        "import pathlib,subprocess,sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])\n"
        f"pathlib.Path({str(marker)!r}).write_text(str(child.pid))\n"
    )
    native = []
    launch = subprocess.Popen

    def remember(*args, **kwargs):
        child = launch(*args, **kwargs)
        native.append(child)
        return child

    def check() -> None:
        if native and native[0].returncode is not None and marker.is_file():
            request.request()
        request.check()

    monkeypatch.setattr(subprocess, "Popen", remember)
    started = time.monotonic()
    with pytest.raises(api.Cancelled):
        run_bounded([sys.executable, "-c", program], timeout=30, checkpoint=check)
    assert time.monotonic() - started < 5
    pid = int(marker.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("The same-group child keeping a capture pipe open survived.")
    assert request.observed


def test_windows_tree_cleanup_is_bounded_and_falls_back_to_owned_child_kill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = []

    class Child:
        pid = 123

        def kill(self):
            called.append("kill")

    def stuck(command, *, timeout, **_kwargs):
        called.append(timeout)
        raise subprocess.TimeoutExpired(command, timeout)

    with monkeypatch.context() as windows:
        windows.setattr(process.os, "name", "nt")
        windows.setattr(process.subprocess, "run", stuck)
        with pytest.raises(subprocess.TimeoutExpired):
            process._kill_tree(cast("subprocess.Popen[bytes]", Child()), time.monotonic() + 3)
    assert called == [process.TREE_KILL_SECONDS, "kill"]
