# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise transport selection, literal operands and exact stdout from real processes."""

import io
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import tomllib
from contextlib import suppress
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from jsonschema import ValidationError
from wcwidth import wcswidth

from odfa11y import publish
from odfa11y.api import Cancelled, CancelRequest, CommitObservation, OutcomeKind, OutputReceipt
from odfa11y.cli import commands, main, transport, windows_output
from tests.fixtures.pdf import text_pdf
from tests.fixtures.schema import assert_cli_schema, assert_discovery_schema
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize(
    ("arguments", "exit_code", "kind", "scope"),
    [
        ([], 4, "invocation-error", None),
        (["--help"], 0, "help", None),
        (["--version"], 0, "version", None),
        (["--", "--version"], 4, "invocation-error", None),
        (["--", "audit", "--help"], 0, "help", "audit"),
        (["--", "audit", "--json", "--help"], 4, "invocation-error", None),
        (["evidence", "verify", "--help"], 0, "help", "evidence verify"),
        (["unknown", "--help"], 4, "invocation-error", None),
        (["evidence", "unknown", "--help"], 4, "invocation-error", "evidence"),
        (["audit", "--json", "--help"], 4, "invocation-error", None),
        (["audit"], 4, "invocation-error", "audit"),
        (["audit", "--bad-option", "file.odt"], 4, "invocation-error", "audit"),
        (
            ["evidence", "verify", "bundle", "--bad-option"],
            4,
            "invocation-error",
            "evidence verify",
        ),
        (["unknown", "--bad-option"], 4, "invocation-error", None),
        (["audit", "file.odt", "--limit", "0"], 4, "invocation-error", "audit"),
        (["audit", "file.odt", "--rule", "UNKNOWN"], 4, "invocation-error", "audit"),
    ],
)
def test_machine_dispatch(arguments, exit_code, kind, scope, capsys) -> None:
    assert main(["--json", *arguments]) == exit_code
    captured = capsys.readouterr()
    validate = assert_discovery_schema if kind == "version" else assert_cli_schema
    response = validate(captured.out)
    assert response["kind"] == kind
    assert response.get("command") == scope
    assert not captured.err


def test_module_entry_point_reports_version_without_native_tools() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "odfa11y", "--json", "--version"],
        capture_output=True,
        check=True,
        timeout=10,
    )
    frame = assert_discovery_schema(result.stdout.decode("utf-8"))
    assert frame["kind"] == "version"
    assert not result.stderr


def test_literal_selector_named_hyphen_and_raw_output(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    make_minimal_odt(tmp_path / "--json")
    assert main(["--json", "audit", "--", "--json"]) == 0
    captured = capsys.readouterr()
    assert assert_cli_schema(captured.out)["payload"]["inputs"][0]["source_name"] == "--json"

    assert main(["plan", "create", "--output", "-", "--", "--json"]) == 0
    captured = capsys.readouterr()
    assert tomllib.loads(captured.out)["plan"]["schema_version"] == 2
    assert not captured.err
    assert not Path("-").exists()

    assert main(["--json", "plan", "create", "--output", "-", "--", "--json"]) == 4
    captured = capsys.readouterr()
    assert assert_cli_schema(captured.out)["kind"] == "invocation-error"
    assert not captured.err

    assert main(["--json", "plan", "create", "--output", "./-", "--", "--json"]) == 0
    captured = capsys.readouterr()
    named = assert_cli_schema(captured.out)["payload"]["representation"]["output"]
    assert named["state"] == "published"
    assert tomllib.loads(Path("-").read_text(encoding="utf-8"))["plan"]["schema_version"] == 2


def test_restrictive_redirects_keep_utf8_machine_output_and_escape_human_paths(tmp_path) -> None:
    source = make_minimal_odt(tmp_path / "notice-車-עברית.odt")
    environment = {**os.environ, "PYTHONIOENCODING": "ascii:strict", "NO_COLOR": "1"}
    human = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [sys.executable, "-m", "odfa11y", "audit", str(source)],
        env=environment,
        capture_output=True,
        check=False,
    )
    machine = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [sys.executable, "-m", "odfa11y", "--json", "audit", str(source)],
        env=environment,
        capture_output=True,
        check=False,
    )
    assert human.returncode == machine.returncode == 0
    assert human.stdout.decode("ascii").count(r"\u8eca") >= 1
    assert not human.stderr
    assert not machine.stderr
    value = assert_cli_schema(machine.stdout.decode("utf-8", errors="strict"))
    assert value["payload"]["inputs"][0]["source_name"] == source.name


@pytest.mark.skipif(os.name == "nt", reason="POSIX bytes argv")
def test_nonunicode_argv_is_refused_before_any_file_lookup() -> None:
    result = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [os.fsencode(sys.executable), b"-m", b"odfa11y", b"--json", b"audit", b"raw-\xff.odt"],
        capture_output=True,
        check=False,
    )
    assert result.returncode == 4
    assert not result.stderr
    value = assert_cli_schema(result.stdout.decode("utf-8", errors="strict"))
    assert value["kind"] == "invocation-error"
    assert r"raw-\udcff.odt" in value["failure"]["message"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX pipe descriptor inheritance")
def test_broken_pipe_is_a_transport_failure_without_a_traceback() -> None:
    read, write = os.pipe()
    os.close(read)
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "odfa11y", "--json", "--version"],
            stdout=write,
            stderr=subprocess.PIPE,
        )
    finally:
        os.close(write)
    _, stderr = process.communicate(timeout=10)
    assert process.returncode == 3
    assert not stderr


@pytest.mark.skipif(os.name != "posix", reason="POSIX raw output wait and parent SIGTERM")
@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("event", [signal.SIGINT, signal.SIGTERM])
def test_full_response_pipe_cancellation_does_not_replay(
    pending: bool, event: signal.Signals
) -> None:
    child_script = """
import json
import os
import subprocess
import signal
import sys
from time import monotonic, sleep

from odfa11y import api
from odfa11y.cli import transport, writer

cancel = api.CancelRequest()
for event in (signal.SIGINT, signal.SIGTERM):
    signal.signal(event, lambda *_: cancel.request())
alarms = 0
def alarm(*_):
    global alarms
    alarms += 1
signal.signal(signal.SIGALRM, alarm)
signal.setitimer(signal.ITIMER_REAL, 0.02, 0.02)
ready, gate = map(int, sys.argv[1:3])
prepare = sys.argv[3] == '1'
if prepare:
    os.write(ready, b'ready')
    assert os.read(gate, 1) == b'x'
else:
    from odfa11y.cli import posix_output
    expect = posix_output._Worker._expect
    marked = False
    def observed_writer(worker, marker, check):
        global marked
        if marker == b'K' and not marked:
            marked = True
            os.write(ready, b'ready')
        return expect(worker, marker, check)
    posix_output._Worker._expect = observed_writer
with writer.delivery(process_owned=True, cancel=cancel):
    response = transport.Response(api.OutcomeKind.PASSED, lambda: {},
                                  publications={'output': api.CommitObservation.COMMITTED})
    code = response.write(machine=True, command='example copy')
previous_alarms = alarms
deadline = monotonic() + 0.2
while alarms == previous_alarms and monotonic() < deadline:
    sleep(0.005)
_, interval = signal.getitimer(signal.ITIMER_REAL)
signal.setitimer(signal.ITIMER_REAL, 0)
os.write(ready, json.dumps([signal.getsignal(signal.SIGALRM) is alarm,
                            alarms > previous_alarms, interval == 0.02, alarms]).encode())
raise SystemExit(code)
"""
    read, write = os.pipe()
    ready, mark = os.pipe()
    gate, release = os.pipe()
    filled = 0
    try:
        os.set_blocking(write, False)
        with suppress(BlockingIOError):
            while True:
                filled += os.write(write, b"x" * 4096)
        os.set_blocking(write, True)
        with subprocess.Popen(  # noqa: S603 Fixed interpreter and synthetic test arguments.
            [sys.executable, "-c", child_script, str(mark), str(gate), str(int(pending))],
            stdout=write,
            stderr=subprocess.PIPE,
            pass_fds=(mark, gate),
            start_new_session=True,
        ) as process:
            try:
                assert select.select([ready], [], [], 10)[0]
                assert os.read(ready, 5) == b"ready"
                sleep(0.1)
                assert os.get_blocking(write)
                os.killpg(process.pid, event)
                if pending:
                    os.write(release, b"x")
                _, diagnostic = process.communicate(timeout=5)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
        assert process.returncode == 3
        assert select.select([ready], [], [], 5)[0]
        same_handler, timer_active, same_interval, alarms = json.loads(os.read(ready, 1024))
        assert same_handler
        assert timer_active
        assert same_interval
        assert alarms > 0
        assert os.get_blocking(write)
        assert b"Committed outputs: output." in diagnostic
        assert b"Verify output state before retrying." in diagnostic
        os.set_blocking(read, False)
        prefix = bytearray()
        with suppress(BlockingIOError):
            while True:
                prefix.extend(os.read(read, 65536))
        assert prefix == b"x" * filled
    finally:
        for descriptor in (read, write, ready, mark, gate, release):
            os.close(descriptor)


@pytest.mark.skipif(os.name != "posix", reason="POSIX inherited pipe ownership")
def test_active_standalone_write_preserves_a_blocking_peer() -> None:
    script = """
import os
import subprocess
import sys
from odfa11y.cli import console_main, posix_output

expect = posix_output._Worker._expect
ready = int(sys.argv[1])
def observe(worker, marker, check):
    if marker == b"K":
        os.write(ready, b"!")
    return expect(worker, marker, check)
posix_output._Worker._expect = observe
del sys.argv[1:]
sys.argv += ["--json", "--version"]
raise SystemExit(console_main())
"""
    read, write = os.pipe()
    watched, ready = os.pipe()
    peer_started, peer_mark = os.pipe()
    prefix = bytearray()
    try:
        os.set_blocking(write, False)
        with suppress(BlockingIOError):
            while True:
                count = os.write(write, b"x" * 4096)
                prefix.extend(b"x" * count)
        os.set_blocking(write, True)
        with subprocess.Popen(  # noqa: S603 Fixed interpreter and synthetic test arguments.
            [sys.executable, "-c", script, str(ready)],
            stdout=write,
            pass_fds=(ready,),
        ) as process:
            try:
                assert select.select([watched], [], [], 10)[0]
                assert os.read(watched, 1) == b"!"
                assert os.get_blocking(write)
                with subprocess.Popen(  # noqa: S603 Fixed interpreter and synthetic arguments.
                    [
                        sys.executable,
                        "-c",
                        "import os,sys; os.write(int(sys.argv[1]), b'!'); os.write(1, b'~')",
                        str(peer_mark),
                    ],
                    stdout=write,
                    pass_fds=(peer_mark,),
                ) as peer:
                    try:
                        assert select.select([peer_started], [], [], 10)[0]
                        assert os.read(peer_started, 1) == b"!"
                        with pytest.raises(subprocess.TimeoutExpired):
                            peer.wait(timeout=0.1)
                        assert process.poll() is None
                        received = bytearray()
                        while len(received) < len(prefix):
                            assert select.select([read], [], [], 5)[0]
                            received.extend(os.read(read, len(prefix) - len(received)))
                        assert received == prefix
                        assert peer.wait(timeout=5) == process.wait(timeout=5) == 0
                    finally:
                        if peer.poll() is None:
                            peer.kill()
                            peer.wait(timeout=5)
                assert os.get_blocking(write)
                os.set_blocking(read, False)
                result = bytearray()
                with suppress(BlockingIOError):
                    while True:
                        result.extend(os.read(read, 4096))
                assert result.count(b"~") == 1
                assert (
                    assert_discovery_schema(result.replace(b"~", b"").decode())["kind"] == "version"
                )
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
    finally:
        for fd in (read, write, watched, ready, peer_started, peer_mark):
            os.close(fd)


@pytest.mark.skipif(os.name != "posix", reason="POSIX job suspension and parent death")
@pytest.mark.parametrize("kill_owner", [False, True])
def test_blocking_output_worker_obeys_job_and_owner_lifetime(kill_owner: bool) -> None:
    script = """
import os
import sys
from odfa11y.cli import console_main, posix_output

ready = int(sys.argv[1])
expect = posix_output._Worker._expect
def observe(worker, marker, check):
    if marker == b"K":
        os.write(ready, str(worker.child.pid).encode())
    return expect(worker, marker, check)
posix_output._Worker._expect = observe
sys.argv = ["odfa11y", "--json", "--version"]
raise SystemExit(console_main())
"""
    read, write = os.pipe()
    watched, ready = os.pipe()
    output_polls = select.poll()
    output_polls.register(read, select.POLLHUP)
    owner = None
    helper_pid = None
    stopped = False
    filled = 0
    try:
        os.set_blocking(write, False)
        with suppress(BlockingIOError):
            while True:
                filled += os.write(write, b"x" * 4096)
        os.set_blocking(write, True)
        owner = subprocess.Popen(  # noqa: S603 Fixed interpreter and synthetic test arguments.
            [sys.executable, "-c", script, str(ready)],
            stdout=write,
            pass_fds=(ready,),
            start_new_session=True,
        )
        os.close(write)
        write = None
        assert select.select([watched], [], [], 10)[0]
        helper_pid = int(os.read(watched, 32))
        assert not output_polls.poll(100)
        assert owner.poll() is None
        assert os.getpgid(helper_pid) == owner.pid
        with io.FileIO(read, "rb", closefd=False) as sink:
            if kill_owner:
                owner.kill()
                assert owner.wait(timeout=5) == -signal.SIGKILL
                # Check closure while all the original bytes are still queued.
                deadline = monotonic() + 3
                while not output_polls.poll(0) and monotonic() < deadline:
                    sleep(0.01)
                assert output_polls.poll(0) == [(read, select.POLLHUP)]
                assert sink.readall() == b"x" * filled
            else:
                os.killpg(owner.pid, signal.SIGSTOP)
                stopped = True
                _, status = os.waitpid(owner.pid, os.WUNTRACED)
                assert os.WIFSTOPPED(status)
                assert sink.read(filled) == b"x" * filled
                assert not select.select([read], [], [], 0.3)[0]
                os.killpg(owner.pid, signal.SIGCONT)
                stopped = False
                assert owner.wait(timeout=5) == 0
                assert assert_discovery_schema(sink.readall().decode())["kind"] == "version"
        helper_pid = None
    finally:
        if owner is not None and stopped:
            os.killpg(owner.pid, signal.SIGCONT)
        if owner is not None and owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        if helper_pid is not None and not output_polls.poll(0):
            with suppress(ProcessLookupError):
                os.kill(helper_pid, signal.SIGKILL)
        for fd in (read, write, watched, ready):
            if fd is not None:
                os.close(fd)


def _wait_for_queued_bytes(descriptor: int, expected: int) -> None:
    import fcntl  # noqa: PLC0415 POSIX-only descriptor observation.
    import termios  # noqa: PLC0415 POSIX-only descriptor observation.
    from array import array  # noqa: PLC0415 POSIX-only descriptor observation.

    queued = array("i", [0])
    deadline = monotonic() + 5
    while queued[0] != expected:
        assert monotonic() < deadline
        sleep(0.01)
        fcntl.ioctl(descriptor, termios.FIONREAD, queued, True)


@pytest.mark.skipif(os.name != "posix", reason="POSIX FIFO capacity and group suspension")
def test_fifo_partial_capacity_does_not_leave_an_oversized_write_in_flight() -> None:
    script = """
import os
import sys
from odfa11y.cli.posix_output import OutputWriter, _Worker

body = b"y" * 16384
ready = int(sys.argv[1])
send = _Worker._send
def observe(worker, data, check):
    if data.nbytes > 8:
        os.write(ready, b"!")
    return send(worker, data, check)
_Worker._send = observe
worker = OutputWriter()
try:
    assert worker.write(1, body, lambda: None) == len(body)
finally:
    worker.close()
"""

    read, write = os.pipe()
    watched, ready = os.pipe()
    owner = None
    stopped = False
    filled = 0
    try:
        quantum = os.fpathconf(write, "PC_PIPE_BUF")
        os.set_blocking(write, False)
        with suppress(BlockingIOError):
            while True:
                filled += os.write(write, b"x" * quantum)
        os.set_blocking(write, True)
        assert 0 < quantum <= filled
        owner = subprocess.Popen(  # noqa: S603 Fixed interpreter and synthetic test arguments.
            [sys.executable, "-c", script, str(ready)],
            stdout=write,
            pass_fds=(ready,),
            start_new_session=True,
        )
        os.close(write)
        write = None
        assert select.select([watched], [], [], 10)[0]
        assert os.read(watched, 1) == b"!"
        assert os.read(read, quantum) == b"x" * quantum
        # The sole writer can use the available quantum, then waits for more
        # room. An oversized write can instead stay in the kernel.
        _wait_for_queued_bytes(read, filled)
        os.killpg(owner.pid, signal.SIGSTOP)
        stopped = True
        _, status = os.waitpid(owner.pid, os.WUNTRACED)
        assert os.WIFSTOPPED(status)
        received = bytearray()
        while select.select([read], [], [], 0.3)[0]:
            data = os.read(read, 65536)
            assert data
            received.extend(data)
        assert received == b"x" * (filled - quantum) + b"y" * quantum
        os.killpg(owner.pid, signal.SIGCONT)
        stopped = False
        with io.FileIO(read, "rb", closefd=False) as sink:
            while select.select([read], [], [], 5)[0]:
                data = sink.read(65536)
                if not data:
                    break
                received.extend(data)
        assert owner.wait(timeout=5) == 0
        assert received == b"x" * (filled - quantum) + b"y" * 16384
    finally:
        if stopped:
            os.killpg(owner.pid, signal.SIGCONT)
        if owner is not None and owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        for fd in (read, write, watched, ready):
            if fd is not None:
                os.close(fd)


@pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor atomic-write limit")
@pytest.mark.parametrize("bound", [0, -1, OSError("pipe limit unavailable")])
def test_fifo_uses_portable_quantum_for_an_unknown_bound(
    bound: int | OSError, monkeypatch: pytest.MonkeyPatch
) -> None:
    from odfa11y.cli import posix_output_worker  # noqa: PLC0415 POSIX-only descriptor checks.

    def measure(_descriptor: int, _name: str) -> int:
        if isinstance(bound, OSError):
            raise bound
        return bound

    read, write = os.pipe()
    try:
        monkeypatch.setattr(os, "fpathconf", measure)
        assert posix_output_worker._write_quantum(write) == 512
    finally:
        os.close(read)
        os.close(write)


@pytest.mark.skipif(os.name != "posix", reason="POSIX worker restart and descriptor passing")
def test_posix_output_worker_reuses_one_child_across_destinations() -> None:
    from odfa11y.cli import posix_output  # noqa: PLC0415 POSIX-only worker dependency.

    reader, first = os.pipe()
    second_reader, second = os.pipe()
    writer = posix_output.OutputWriter()
    check = CancelRequest().check
    try:
        assert writer.write(first, b"one", check) == 3
        worker = writer._worker
        assert worker is not None
        assert writer.write(second, b"two", check) == 3
        assert writer.write(first, b"three", check) == 5
        assert writer._worker is worker
        os.close(first)
        first = None
        polls = select.poll()
        polls.register(reader, select.POLLHUP)
        assert polls.poll(1000) == [(reader, select.POLLHUP)]
        with io.FileIO(reader, "rb", closefd=False) as sink:
            assert sink.readall() == b"onethree"
        assert os.read(second_reader, 3) == b"two"
    finally:
        writer.close()
        for fd in (reader, first, second_reader, second):
            if fd is not None:
                os.close(fd)


@pytest.mark.skipif(os.name != "posix", reason="POSIX timer inherited through exec")
@pytest.mark.parametrize("publication", [False, True])
def test_standalone_delivery_with_an_inherited_alarm(tmp_path, publication: bool) -> None:
    launch = """
import os
import signal
import sys

signal.signal(signal.SIGALRM, signal.SIG_IGN)
signal.setitimer(signal.ITIMER_REAL, 30, 30)
os.execv(sys.executable, [sys.executable, "-m", "odfa11y", "--json", *sys.argv[1:]])
"""
    target = tmp_path / "example.fodt"
    args = ["example", "copy", str(target)] if publication else ["--version"]
    result = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic test arguments.
        [sys.executable, "-c", launch, *args],
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0
    assert not result.stderr
    if publication:
        assert assert_cli_schema(result.stdout.decode())["publications"]["output"] == "committed"
        assert target.is_file()
    else:
        assert assert_discovery_schema(result.stdout.decode())["kind"] == "version"


@pytest.mark.skipif(os.name != "posix", reason="POSIX short raw progress write")
@pytest.mark.parametrize("blocking", [False, True])
def test_posix_progress_sends_only_the_remaining_bytes(blocking: bool, monkeypatch) -> None:
    read, write = os.pipe()
    payload = b"Progress: Caf\xc3\xa9.\r\n"
    requested = []
    writer = transport.writer
    deliver = writer._raw_write

    def short_first(state, raw, sink, data):
        requested.append(bytes(data))
        chosen = memoryview(data)[:3] if len(requested) == 1 else data
        return deliver(state, raw, sink, chosen)

    try:
        os.set_blocking(write, blocking)
        monkeypatch.setattr(writer, "_raw_write", short_first)
        with io.FileIO(write, "wb", closefd=False) as raw:
            delivery = writer._Delivery((), CancelRequest())
            try:
                assert writer._write_progress_bytes(delivery, raw, raw.write, payload) == len(
                    payload
                )
            finally:
                if delivery.posix_writer is not None:
                    delivery.posix_writer.close()
        assert requested == [payload, payload[3:]]
        assert os.read(read, len(payload)) == payload
        assert os.get_blocking(write) is blocking
    finally:
        os.close(write)
        os.close(read)


@pytest.mark.parametrize("before", [False, True])
def test_owned_synchronous_console_observes_cancellation_at_write_boundary(
    before: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = transport.writer
    cancel = CancelRequest()
    bytes_sink = io.BytesIO()
    with io.TextIOWrapper(bytes_sink) as console:
        delivery = writer._Delivery((console,), cancel)
        monkeypatch.setattr(writer, "os", SimpleNamespace(name="nt"))
        if before:
            cancel.request()

        def send() -> None:
            with writer._cancellable_file(delivery, console):
                console.write("sent once")
                console.flush()
                cancel.request()

        with pytest.raises(Cancelled):
            send()
        assert bytes_sink.getvalue() == (b"" if before else b"sent once")
    assert cancel.observed


@pytest.mark.skipif(os.name != "nt", reason="Windows synchronous anonymous pipe I/O")
@pytest.mark.parametrize("before_write", [False, True])
def test_windows_pipe_cancellation_reaps_the_raw_worker(before_write: bool) -> None:
    read, write = os.pipe()
    existing = set(threading.enumerate())
    deadline = monotonic() + 0.1
    checks = 0

    def check() -> None:
        nonlocal checks
        checks += 1
        if checks == 2 if before_write else monotonic() >= deadline:
            raise Cancelled

    payload = b"x" * (8 * 1024 * 1024)
    try:
        try:
            with pytest.raises(Cancelled):
                windows_output.write_pipe(write, payload, check)
            assert set(threading.enumerate()) == existing
        finally:
            os.close(write)
        accepted = os.read(read, len(payload))
        assert payload.startswith(accepted)
        assert len(accepted) < len(payload)
        if before_write:
            assert not accepted
    finally:
        os.close(read)


@pytest.mark.skipif(os.name == "nt", reason="POSIX pipe descriptor inheritance")
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_closed_process_pipe_preserves_the_delivery_exit(tmp_path, stream) -> None:
    source = tmp_path / "plain.txt"
    source.write_text("An ordinary non-document fixture.", encoding="utf-8")
    args = [sys.executable, "-m", "odfa11y", "audit", str(source)]
    healthy = subprocess.run(args, capture_output=True, timeout=10, check=False)  # noqa: S603
    assert healthy.returncode == 2

    read, write = os.pipe()
    os.close(read)
    try:
        failed = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic input.
            args,
            stdout=write if stream == "stdout" else subprocess.PIPE,
            stderr=write if stream == "stderr" else subprocess.PIPE,
            timeout=10,
            check=False,
        )
    finally:
        os.close(write)
    assert failed.returncode == 3
    if stream == "stdout":
        assert b"Response delivery failed." in failed.stderr
        assert b"Traceback" not in failed.stderr
    else:
        assert failed.stdout == healthy.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX standard descriptor manipulation")
@pytest.mark.parametrize("descriptor", [1, 2])
def test_already_closed_process_descriptor_stays_neutralized_at_shutdown(
    tmp_path, descriptor
) -> None:
    source = tmp_path / "plain.txt"
    source.write_text("An ordinary non-document fixture.", encoding="utf-8")
    child = """
import os
import sys
from odfa11y.cli import console_main
os.close(int(sys.argv.pop(1)))
raise SystemExit(console_main())
"""
    completed = subprocess.run(  # noqa: S603 Fixed interpreter and synthetic input.
        [sys.executable, "-c", child, str(descriptor), "audit", str(source)],
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 3
    assert b"Exception ignored" not in completed.stderr
    if descriptor == 1:
        assert b"Response delivery failed." in completed.stderr
    else:
        assert b"Audit found errors" in completed.stdout


def test_failed_embedded_stderr_is_neither_retried_nor_redirected(
    tmp_path, monkeypatch, capsys
) -> None:
    source = tmp_path / "plain.txt"
    source.write_text("An ordinary non-document fixture.", encoding="utf-8")
    attempts = []

    class BrokenDiagnostic:
        encoding = "utf-8"

        def isatty(self) -> bool:
            return False

        def write(self, text: str) -> int:
            attempts.append(text)
            raise BrokenPipeError

        def fileno(self) -> int:
            pytest.fail("The CLI inspected a caller-owned descriptor after delivery failed.")

    diagnostic = BrokenDiagnostic()
    with monkeypatch.context() as environment:
        environment.setattr(sys, "stderr", diagnostic)
        environment.setattr(sys, "__stderr__", diagnostic)
        assert main(["audit", str(source)]) == 3
        assert sys.stderr is diagnostic
    assert len(attempts) == 1
    assert "Audit found errors" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("arguments", "exit_code"),
    [(["audit", "--help"], 0), (["audit", "--unknown-flag", "source.odt"], 4), ([], 4)],
)
def test_human_help_and_usage_can_deliver_plain_text_after_layout_failure(
    arguments, exit_code, capsys, monkeypatch
) -> None:
    def unrenderable(*_args, **_kwargs):
        message = "Synthetic shared formatter failure"
        raise ValueError(message)

    monkeypatch.setattr(transport, "display_text", unrenderable)
    assert main(arguments) == exit_code
    observed = capsys.readouterr()
    output, unused = (observed.err, observed.out) if exit_code else (observed.out, observed.err)
    assert output.startswith("usage: odfa11y")
    if "--unknown-flag" in arguments:
        assert "unrecognized arguments: --unknown-flag" in output
    assert not unused
    assert "Traceback" not in output


@pytest.mark.parametrize("option", ["--help", "--version", "--json"])
def test_human_root_terminator_does_not_dispatch_literal_options(option, capsys) -> None:
    assert main(["--", option]) == 4
    captured = capsys.readouterr()
    assert not captured.out
    assert "error:" in captured.err


@pytest.mark.parametrize(
    ("arguments", "columns", "code", "scope"),
    [
        (["audit", "--width", "30", "--bad-option", "source.odt"], "180", 4, "audit"),
        (["audit", "--width", "30"], "180", 4, "audit"),
        (["audit", "--bad-option", "source.odt"], "30", 4, "audit"),
        (["audit", "--width", "30", "--help"], "180", 0, "audit"),
        (["audit", "--help"], "30", 0, "audit"),
        (["evidence", "verify", "bundle", "--bad-option"], "30", 4, "evidence verify"),
        (["evidence", "verify", "--help"], "30", 0, "evidence verify"),
    ],
)
def test_human_usage_and_help_keep_leaf_scope_and_width(
    arguments, columns, code, scope, capsys, *, monkeypatch
) -> None:
    monkeypatch.setenv("COLUMNS", columns)
    assert main(arguments) == code
    observed = capsys.readouterr()
    text, other = (observed.err, observed.out) if code else (observed.out, observed.err)
    assert not other
    assert " ".join(text.split()).startswith(f"usage: odfa11y {scope} ")
    assert all(wcswidth(line) <= 30 for line in text.splitlines())
    if "--bad-option" in arguments:
        assert "unrecognized arguments: --bad-option" in " ".join(text.split())


def test_option_like_path_after_leaf_terminator_reaches_audit(
    tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    make_minimal_odt(tmp_path / "--bad-option")
    assert main(["--json", "audit", "--", "--bad-option"]) == 0
    captured = capsys.readouterr()
    payload = assert_cli_schema(captured.out)["payload"]
    assert payload["inputs"][0]["source_name"] == "--bad-option"
    assert not captured.err


@pytest.mark.parametrize("phase", ["projection", "encode"])
def test_failed_machine_encoding_after_commit_delivers_one_minimal_frame(
    phase, monkeypatch, tmp_path, capsys
) -> None:
    def fail(*_args, **_kwargs):
        message = "Synthetic private implementation detail"
        raise ValueError(message)

    if phase == "projection":
        monkeypatch.setattr(OutputReceipt, "as_dict", fail)
    else:
        monkeypatch.setattr(transport, "_encode", fail)
    output = tmp_path / "first-run.fodt"
    assert main(["--json", "example", "copy", str(output)]) == 3
    assert output.read_bytes().startswith(b"<?xml")
    observed = capsys.readouterr()
    assert not observed.err
    assert assert_cli_schema(observed.out) == {
        "schema_version": 3,
        "kind": "internal-failure",
        "command": "example copy",
        "outcome_kind": "execution-failure",
        "publications": {"output": "committed"},
        "next_action": "verify-output",
    }


@pytest.mark.parametrize("fault", ["short", "interrupt", "flush"])
def test_interrupted_or_partial_machine_delivery_makes_no_second_write(
    fault, monkeypatch, capsys
) -> None:
    writes = []

    class BrokenOutput:
        def write(self, data: bytes) -> int:
            if len(writes):
                pytest.fail("A machine frame was attempted twice.")
            writes.append(data)
            if fault == "interrupt":
                raise KeyboardInterrupt
            return len(data) - 1 if fault == "short" else len(data)

        def flush(self) -> None:
            message = "Synthetic stream close"
            raise OSError(message)

    with monkeypatch.context() as environment:
        environment.setattr(sys, "stdout", SimpleNamespace(buffer=BrokenOutput()))
        assert main(["--json", "--version"]) == 3
    assert len(writes) == 1
    assert json.loads(writes[0])["kind"] == "version"
    assert not capsys.readouterr().err


@pytest.mark.parametrize("cutoff", ["domain-stop", "completed-frame"])
def test_response_preserves_the_outcome_already_established(cutoff, capsys, monkeypatch) -> None:
    cancel = CancelRequest()
    stopped = cutoff == "domain-stop"
    if stopped:
        cancel.request()
        with pytest.raises(Cancelled):
            cancel.check()
    else:
        send = transport.writer.utf8

        def late_stop(data):
            send(data)
            cancel.request()

        monkeypatch.setattr(transport.writer, "utf8", late_stop)
    outcome = OutcomeKind.EXECUTION_FAILURE if stopped else OutcomeKind.PASSED
    with transport.writer.delivery(process_owned=False, cancel=cancel):
        response = transport.Response(outcome, lambda: {"established": cutoff})
        assert response.write(machine=True, command="example copy") == (3 if stopped else 0)
    stdout, stderr = capsys.readouterr()
    assert not stderr
    frame = json.loads(stdout)
    assert frame["kind"] == "result"
    assert frame["payload"] == {"established": cutoff}


def test_interrupted_human_preparation_reports_the_actual_file_commit(
    tmp_path, monkeypatch, capsys
) -> None:
    def interrupted_render(_receipt):
        raise KeyboardInterrupt

    monkeypatch.setattr(commands, "_receipt_text", interrupted_render)
    output = tmp_path / "guide.fodt"
    assert main(["example", "copy", str(output)]) == 3
    assert output.read_bytes().startswith(b"<?xml")
    observed = capsys.readouterr()
    assert not observed.out
    assert "Response preparation interrupted." in observed.err
    assert "Committed outputs: output." in observed.err
    assert "Verify output state before retrying." in observed.err


def test_failed_shared_formatter_can_report_the_commit_on_stderr(
    tmp_path, monkeypatch, capsys
) -> None:
    def unrenderable(*_args, **_kwargs):
        message = "Synthetic shared formatter failure"
        raise ValueError(message)

    monkeypatch.setattr(transport, "display_text", unrenderable)
    output = tmp_path / "guide.fodt"
    assert main(["example", "copy", str(output)]) == 3
    assert output.is_file()
    observed = capsys.readouterr()
    assert not observed.out
    assert "Response preparation failed." in observed.err
    assert "Committed outputs: output." in observed.err


@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("fault", ["short", "interrupt", "flush"])
def test_failed_human_or_raw_delivery_never_retries_stdout(raw, fault, monkeypatch, capsys) -> None:
    attempts = []
    delivered = []

    class BrokenOutput:
        encoding = "utf-8"

        def write(self, text: str) -> int:
            attempts.append(text)
            if fault == "flush":
                delivered.append(text)
                return len(text)
            delivered.append(text[:3])
            if fault == "interrupt":
                raise KeyboardInterrupt
            return 3

        def flush(self) -> None:
            message = "Synthetic stream close"
            raise BrokenPipeError(message)

    text = "one response"
    response = transport.Response(
        OutcomeKind.PASSED,
        text=None if raw else lambda: text,
        raw=text.encode("utf-8") if raw else None,
        publications={
            "output": CommitObservation.COMMITTED,
            "other": CommitObservation.UNKNOWN,
            "unused": CommitObservation.NOT_REQUESTED,
        },
    )
    with monkeypatch.context() as environment:
        environment.setattr(sys, "stdout", BrokenOutput())
        assert response.write(machine=False, command="example copy") == 3
    payload = text if raw else text + "\n"
    assert attempts == [payload]
    assert delivered == [payload if fault == "flush" else payload[:3]]
    observed = capsys.readouterr()
    assert not observed.out
    assert "Response delivery failed." in observed.err
    assert "Committed outputs: output." in observed.err
    assert "Outputs with unknown commit state: other." in observed.err
    assert "unused" not in observed.err
    assert "Verify output state before retrying." in observed.err


def test_response_diagnostic_is_best_effort_and_without_unobserved_output_advice(
    capsys, monkeypatch
) -> None:
    def fail():
        message = "Synthetic private render detail"
        raise ValueError(message)

    response = transport.Response(OutcomeKind.PASSED, text=fail)
    assert response.write(machine=False, command="doctor") == 3
    observed = capsys.readouterr()
    assert not observed.out
    assert observed.err == "Response preparation failed.\n"

    def broken_stderr(*_args, **_kwargs):
        raise transport.writer.OutputUnavailable

    monkeypatch.setattr(transport.writer, "err", broken_stderr)
    assert response.write(machine=False, command="doctor") == 3
    assert capsys.readouterr() == ("", "")


def test_ready_raw_output_survives_a_failed_diagnostic_builder(capsys) -> None:
    def unavailable() -> str:
        message = "Synthetic private diagnostic exception"
        raise RuntimeError(message)

    raw = b'{"ready":true}\n'
    response = transport.Response(
        OutcomeKind.ERRORS,
        raw=raw,
        diagnostic=unavailable,
        publications={"output": CommitObservation.COMMITTED},
    )
    assert response.write(machine=False, command="compare") == 3
    observed = capsys.readouterr()
    assert observed.out.encode("utf-8") == raw
    assert "Response diagnostic preparation failed." in observed.err
    assert "Committed outputs: output." in observed.err
    assert "Synthetic private" not in observed.err


LEAVES = (
    "audit",
    "compare",
    "doctor",
    "run",
    "export",
    "explain",
    "config show",
    "example copy",
    "batch run",
    "batch preview",
    "batch generate-plans",
    "remediate preview",
    "remediate publish",
    "plan create",
    "plan diff",
    "plan check",
    "plan format",
    "evidence verify",
    "evidence prepare-review",
    "evidence finalize-review",
    "evidence prepare-attachment",
)


def test_machine_help_leaves_and_reference_exist(capsys) -> None:
    schema_path = Path(__file__).parents[2] / "src/odfa11y/schemas/cli.schema.json"
    schema = json.loads(schema_path.read_bytes())
    for name in LEAVES:
        path = name.split()
        assert main(["--json", "--", *path, "--help"]) == 0
        captured = capsys.readouterr()
        descriptor = assert_cli_schema(captured.out)["descriptor"]
        assert not captured.err
        assert descriptor["path"] == path
        assert descriptor["commands"] == []
        reference = f"result-{name.replace(' ', '-')}"
        assert descriptor["result_schema"] == f"urn:odfa11y:schema:cli#/$defs/{reference}"
        assert reference in schema["$defs"]
    assert len(schema["$defs"]) == len(LEAVES)


def test_machine_help_describes_operand_arity_and_restricted_modes(capsys) -> None:
    assert main(["--json", "evidence", "finalize-review", "--help"]) == 0
    descriptor = assert_cli_schema(capsys.readouterr().out)["descriptor"]
    operands = [arg for arg in descriptor["arguments"] if not arg["flags"]]
    assert [(arg["id"], arg["arity"], arg["required"]) for arg in operands] == [
        ("directory", 1, True),
        ("draft", 1, True),
    ]
    assert descriptor["outputs"] == ["text", "json"]
    assert main(["--json", "audit", "--help"]) == 0
    descriptor = assert_cli_schema(capsys.readouterr().out)["descriptor"]
    assert descriptor["outputs"] == ["text", "json", "raw-sarif"]
    by_id = {argument["id"]: argument for argument in descriptor["arguments"]}
    assert by_id["sources"]["arity"] == "+"
    assert by_id["pdf_target"]["choices"] == ["ua1", "ua2", "wt1a", "wt1r"]


def test_config_help_exposes_inherited_defaults_without_turning_them_into_flags(capsys) -> None:
    assert main(["--json", "config", "show", "--help"]) == 0
    help_result = assert_cli_schema(capsys.readouterr().out)
    args = {item["id"]: item for item in help_result["descriptor"]["arguments"]}
    assert args["profile"]["default"] == "pdf"
    assert args["timeout"]["default"] == 120
    assert "quiet" not in args
    assert main(["--json", "config", "show", "--profile", "source"]) == 0
    settings = assert_cli_schema(capsys.readouterr().out)["payload"]
    assert settings["origins"]["timeout"] == "default"
    assert not settings["applicability"]["timeout"]["active"]


@pytest.mark.parametrize(
    ("words", "choice"),
    [
        (["--", "au"], "audit"),
        (["--json", "--", "batch", "pr"], "preview"),
        (["--", "batch", "run", "--res"], "--resume"),
        (["--", "audit", "--", "--det"], ""),
        (["audit", "--source-root", "--det"], ""),
    ],
)
def test_bash_completion_understands_root_and_leaf_terminators(words, choice) -> None:
    if (bash := shutil.which("bash")) is None:
        pytest.skip("Bash is unavailable on this host")
    completion = Path(__file__).parents[2] / "docs/odfa11y.bash"
    script = """
        source "$1"
        shift
        COMP_WORDS=(odfa11y "$@")
        COMP_CWORD=$(("${#COMP_WORDS[@]}" - 1))
        _odfa11y_complete
        printf '%s\n' "${COMPREPLY[@]}"
    """
    result = subprocess.run(  # noqa: S603 Fixed local Bash script and synthetic operands.
        [bash, "--noprofile", "--norc", "-c", script, "_", str(completion), *words],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == choice
    assert not result.stderr


def test_machine_result_rejects_retired_envelope_and_a_redundant_outcome(tmp_path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    assert main(["--json", "audit", str(source)]) == 2
    result = assert_cli_schema(capsys.readouterr().out)
    assert result["outcome_kind"] == "errors"
    assert result["payload"]["inspection_outcome"] == "errors"
    with pytest.raises(ValidationError):
        assert_cli_schema(json.dumps({**result, "schema_version": 2}) + "\n")
    result["payload"]["outcome_kind"] = "passed"
    with pytest.raises(ValidationError):
        assert_cli_schema(json.dumps(result) + "\n")


def test_named_plan_reports_distinct_target_before_opening_missing_source(tmp_path, capsys) -> None:
    source = tmp_path / "missing.fodt"
    output = tmp_path / "occupied.toml"
    before = b"existing output"
    output.write_bytes(before)
    assert main(["--json", "plan", "create", str(source), "--output", str(output)]) == 4
    first = assert_cli_schema(capsys.readouterr().out)
    assert first["failure"]["code"] == "output-occupied"
    assert first["failure"]["remedy"]["action"] == "replace-regular-file"
    assert output.read_bytes() == before

    assert main(["--json", "plan", "format", str(output), "--output", str(output)]) == 4
    collision = assert_cli_schema(capsys.readouterr().out)
    assert collision["failure"]["remedy"]["action"] == "choose-distinct-file"
    assert output.read_bytes() == before


def test_compare_observes_no_images_and_retains_independent_failed_delivery(
    tmp_path, capsys, monkeypatch
):
    left = text_pdf(tmp_path / "left.pdf", [["First actual line"]])
    right = text_pdf(tmp_path / "right.pdf", [["Other actual line"]])
    diff = tmp_path / "differences"
    report = tmp_path / "report.sarif"
    args = [
        "--diff-dir",
        str(diff),
        "--source-root",
        str(tmp_path),
        "--sarif",
        str(report),
    ]
    assert main(["--json", "compare", str(left), str(left), *args]) == 0
    normal = assert_cli_schema(capsys.readouterr().out)
    assert normal["publications"] == {"differences": "no-images", "sarif": "committed"}
    assert normal["payload"]["difference_state"] == "no-images"
    assert not diff.exists()
    assert report.is_file()
    report.unlink()

    assert main(["--json", "compare", str(left), str(right), *args]) == 2
    dual = assert_cli_schema(capsys.readouterr().out)
    assert dual["publications"] == {"differences": "committed", "sarif": "committed"}
    assert report.is_file()
    assert list(diff.glob("*.png"))
    diff.rename(tmp_path / "retained-differences")
    report.unlink()

    original = publish._commit_file

    def refuse_receipt(staging, destination, *args, **kwargs):
        if destination == report:
            message = "Synthetic permission failure on the SARIF output."
            raise PermissionError(message)
        return original(staging, destination, *args, **kwargs)

    def fail_encoding(_value):
        message = "Synthetic serialization failure after actual comparison."
        raise ValueError(message)

    monkeypatch.setattr(publish, "_commit_file", refuse_receipt)
    monkeypatch.setattr(transport, "_encode", fail_encoding)
    assert main(["--json", "compare", str(left), str(right), *args]) == 3
    minimal = assert_cli_schema(capsys.readouterr().out)
    assert minimal["kind"] == "internal-failure"
    assert minimal["publications"] == {"differences": "committed", "sarif": "unpublished"}
    assert minimal["next_action"] == "verify-output"
    assert list(diff.glob("*.png"))
    assert not report.exists()
