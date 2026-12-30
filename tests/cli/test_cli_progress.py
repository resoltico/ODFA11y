# SPDX-License-Identifier: AGPL-3.0-only
"""Progress reaches interactive stderr before work and never changes evidence facts."""

import codecs
import importlib
import io
import sys
from typing import override
lazy from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.cli import console_main, main, writer
from odfa11y.cli.progress import progress_callback
from odfa11y.errors import IoFailure, OutputOccupied
from odfa11y.plans.fidelity import Pagination
from odfa11y.progress import ProgressEvent, Step, StepState
from odfa11y.run import publication as run_publication
from odfa11y.status import Profile
from tests.batch.test_batch import write_batch_file
from tests.fixtures.plans import plan_header, reviewed_plan
from tests.fixtures.runs import RunSettings, execute, run_batch
from tests.fixtures.writer import make_minimal_odt


class Terminal(io.StringIO):
    """A terminal stream with inspectable append-only output."""

    @override
    def isatty(self) -> bool:
        """Report an interactive stream.

        Returns
        -------
        bool
            True for terminal-only progress tests.

        """
        return True


class FailedTerminal(Terminal):
    """A disconnected terminal must not stop document processing."""

    @override
    def write(self, _text: str) -> int:
        """Fail every write.

        Raises
        ------
        OSError
            The terminal has disconnected.

        """
        msg = "Disconnected terminal"
        raise OSError(msg)


@pytest.mark.parametrize("output_format", ["json", "sarif"])
def test_machine_formats_never_get_progress(
    monkeypatch: pytest.MonkeyPatch, output_format: str
) -> None:
    terminal = Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    assert progress_callback(output_format) is None
    assert not terminal.getvalue()


def test_redirected_stderr_has_no_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stderr", io.StringIO())
    assert progress_callback("text") is None


def test_unavailable_terminal_probe_disables_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable() -> bool:
        message = "Controlled terminal probe failure."
        raise OSError(message)

    terminal = Terminal()
    monkeypatch.setattr(terminal, "isatty", unavailable)
    monkeypatch.setattr(sys, "stderr", terminal)
    assert progress_callback("text") is None
    assert not terminal.getvalue()


def test_interrupted_terminal_probe_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted() -> bool:
        raise KeyboardInterrupt

    terminal = Terminal()
    monkeypatch.setattr(terminal, "isatty", interrupted)
    monkeypatch.setattr(sys, "stderr", terminal)
    with pytest.raises(KeyboardInterrupt):
        progress_callback("text")


@pytest.mark.parametrize("quiet", [False, True])
def test_closed_caller_stderr_does_not_prevent_source_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, quiet: bool
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    output = tmp_path / "evidence"
    log = tmp_path / "caller.log"
    with log.open("w", encoding="utf-8") as stderr:
        stderr.write("The caller owns this stream.")
    arguments = [
        "run",
        str(source),
        "--plan",
        str(plan),
        "--output-dir",
        str(output),
        "--profile",
        "source",
        *(["--quiet"] if quiet else []),
    ]
    with monkeypatch.context() as environment:
        environment.setattr(sys, "stderr", stderr)
        assert main(arguments) == 0
        assert sys.stderr is stderr
        assert stderr.closed
    assert log.read_text(encoding="utf-8") == "The caller owns this stream."
    assert api.verify_evidence(output).integrity == "passed"
    assert "Evidence saved" in capsys.readouterr().out


def test_closed_caller_stderr_still_fails_required_diagnostic_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    source = tmp_path / "ordinary.txt"
    source.write_text("An ordinary non-document fixture.", encoding="utf-8")
    with (tmp_path / "caller.log").open("w", encoding="utf-8") as stderr:
        pass
    with monkeypatch.context() as environment:
        environment.setattr(sys, "stderr", stderr)
        assert main(["audit", str(source)]) == 3
        assert sys.stderr is stderr
        assert stderr.closed
    assert "Audit found errors" in capsys.readouterr().out


def test_progress_is_append_only_and_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal = Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    callback = progress_callback("text")
    assert callback is not None
    callback(ProgressEvent(Step.EXPORT_SOURCE, StepState.RUNNING))
    callback(ProgressEvent(Step.EXPORT_SOURCE, StepState.COMPLETED))
    assert terminal.getvalue() == (
        "Progress: Source PDF export: running\nProgress: Source PDF export: completed\n"
    )


def test_pipeline_progress_precedes_work_and_publication(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    output = tmp_path / "evidence"
    events: list[tuple[str, str]] = []

    def observe(event: ProgressEvent) -> None:
        name, status = event.step, event.state
        if name == "prepare" and status == "running":
            assert not output.exists()
        if name == "publish-evidence":
            assert output.exists() == (status == "completed")
        events.append((name, status))

    result = execute(
        source,
        reviewed_plan(source, (), Pagination.SAME()),
        output,
        RunSettings(profile=Profile.parse("source"), on_progress=observe),
    )
    assert events[0] == ("prepare", "running")
    assert events[-2:] == [("publish-evidence", "running"), ("publish-evidence", "completed")]
    assert events.index(("export-source", "running")) < events.index(("export-source", "skipped"))
    assert ("export-source", "skipped") in events
    assert "on_progress" not in result.as_dict()
    assert (output / "run.json").exists()


def test_failed_progress_stream_does_not_prevent_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    monkeypatch.setattr("sys.stderr", FailedTerminal())
    output = tmp_path / "evidence"
    execute(
        source,
        reviewed_plan(source, (), Pagination.SAME()),
        output,
        RunSettings(profile=Profile.parse("source"), on_progress=progress_callback("text")),
    )
    assert (output / "run.json").exists()


def test_batch_progress_contains_fixed_steps_and_published_status_only(tmp_path: Path) -> None:
    make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(
        plan_header(tmp_path / "doc.odt")
        + '[decisions."document.metadata"]\ntitle="T"\nlanguage="en"'
    )
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    events: list[tuple[str, str]] = []
    record = run_batch(
        manifest,
        tmp_path / "batch",
        RunSettings(profile=Profile.parse("source")),
        on_progress=lambda event: events.append((event.step, event.state)),
    )
    assert events[0] == ("batch-item", "running")
    assert events[-1] == ("batch-item", "completed")
    assert ("prepare", "running") in events
    assert record.items[0].status == "recorded"
    assert str(tmp_path) not in str(events)


def test_publication_failure_never_emits_passed_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    events: list[tuple[str, str]] = []

    def unavailable_bundle(*_args: object, **_kwargs: object) -> dict[str, str]:
        msg = "Evidence storage unavailable"
        raise OSError(msg)

    monkeypatch.setattr(run_publication, "write_bundle", unavailable_bundle)
    with pytest.raises(IoFailure, match="storage unavailable"):
        execute(
            source,
            reviewed_plan(source, (), Pagination.SAME()),
            tmp_path / "evidence",
            RunSettings(
                profile=Profile.parse("source"),
                on_progress=lambda event: events.append((event.step, event.state)),
            ),
        )
    assert events[-2:] == [("publish-evidence", "running"), ("publish-evidence", "failed")]
    assert ("publish-evidence", "completed") not in events


def test_batch_interruption_emits_no_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_minimal_odt(tmp_path / "doc.odt")
    (tmp_path / "plan.toml").write_text(
        plan_header(tmp_path / "doc.odt")
        + '[decisions."document.metadata"]\ntitle="T"\nlanguage="en"'
    )
    manifest = write_batch_file(tmp_path, [("one", "doc.odt", "plan.toml")])
    events: list[tuple[str, str]] = []

    def interrupted_pipeline(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(
        importlib.import_module("odfa11y.application.run"), "execute", interrupted_pipeline
    )
    record = run_batch(
        manifest,
        tmp_path / "batch",
        RunSettings(profile=Profile.parse("source")),
        on_progress=lambda event: events.append((event.step, event.state)),
    )
    assert record.outcome_kind == "execution-failure"
    assert record.remaining_ids == ("one",)
    assert events[0] == ("batch-item", "running")
    assert events[-1] == ("batch-item", "interrupted")
    assert ("batch-item", "completed") not in events
    assert (tmp_path / "batch" / "batch.json").exists()


def test_observer_is_excluded_from_options_identity() -> None:
    plain = RunSettings(profile=Profile.parse("source"))
    observed = RunSettings(profile=Profile.parse("source"), on_progress=lambda _event: None)
    assert plain == observed
    assert repr(plain) == repr(observed)
    assert plain.profile == observed.profile


@pytest.mark.parametrize(
    ("failure", "status"),
    [(OutputOccupied("Unsafe publication"), "failed"), (KeyboardInterrupt(), "interrupted")],
)
def test_publication_observes_domain_failure_and_interruption_without_replacing_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: OutputOccupied | KeyboardInterrupt,
    status: str,
) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    events: list[tuple[str, str]] = []

    def failed_bundle(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise failure

    monkeypatch.setattr(run_publication, "write_bundle", failed_bundle)
    with pytest.raises(type(failure)) as caught:
        execute(
            source,
            reviewed_plan(source, (), Pagination.SAME()),
            tmp_path / "evidence",
            RunSettings(
                profile=Profile.parse("source"),
                on_progress=lambda event: events.append((event.step, event.state)),
            ),
        )
    assert caught.value is failure
    assert events[-2:] == [("publish-evidence", "running"), ("publish-evidence", status)]
    assert ("publish-evidence", "completed") not in events


def test_interactive_progress_retains_escaped_item_identity(monkeypatch) -> None:
    terminal = Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    monkeypatch.setenv("NO_COLOR", "1")
    callback = progress_callback("text")
    assert callback is not None
    callback(ProgressEvent(Step.BATCH_ITEM, StepState.RUNNING, item="reviewed"))
    callback(ProgressEvent(Step.AUDIT_SOURCE, StepState.COMPLETED, item="malformed\x1b[31m\n"))
    assert terminal.getvalue() == (
        "Progress: [reviewed] Process batch item: running\n"
        "Progress: [malformed\\x1b[31m\\x0a] Source audit: completed\n"
    )
    assert "\x1b" not in terminal.getvalue()


def test_terminal_progress_describes_completion_separately_from_failed_gates(
    tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    assert main(["audit", str(source)]) == 2
    observed = capsys.readouterr()
    assert "META001" in observed.out
    assert "Audit found errors" in observed.out
    assert "Progress: Audit document: completed" in observed.err

    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source))
    args = [
        "--profile",
        "source",
        "--output-dir",
        str(tmp_path / "evidence"),
    ]
    assert main(["run", str(source), "--plan", str(plan), *args]) == 2
    observed = capsys.readouterr()
    assert "Candidate audit. Completion: Completed. Gate: Blocked." in observed.out
    assert "Progress: Candidate audit: completed" in observed.err
    assert "Progress: Candidate PDF export: skipped" in observed.err


@pytest.mark.parametrize("partial", [False, True])
def test_embedded_progress_respects_possible_buffered_data_after_cancellation(
    tmp_path, capsys, monkeypatch, partial
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    terminal = Terminal()
    monkeypatch.setattr(sys, "stderr", terminal)
    complete_write = writer._complete_write
    progress_writes = []

    def interrupted_write(write, text):
        if text.startswith("Progress:"):
            progress_writes.append(text)
            if partial:
                write("Progress: Au")
            raise KeyboardInterrupt
        return complete_write(write, text)

    monkeypatch.setattr(writer, "_complete_write", interrupted_write)
    assert main(["audit", str(source)]) == 3
    assert len(progress_writes) == 1
    assert not capsys.readouterr().out
    expected = "Progress: Au" if partial else "error: Command interrupted.\n"
    assert terminal.getvalue() == expected


def test_embedded_progress_uses_caller_text_writes_and_newlines(
    tmp_path, capsys, monkeypatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    calls = []

    class TerminalBuffer(io.BytesIO):
        def isatty(self) -> bool:
            return True

    class CallerTerminal(io.TextIOWrapper):
        def write(self, text: str) -> int:
            calls.append(text)
            return super().write(text)

    buffer = TerminalBuffer()
    with CallerTerminal(buffer, encoding="utf-8", newline="\r\n", line_buffering=True) as terminal:
        with monkeypatch.context() as environment:
            environment.setattr(sys, "stderr", terminal)
            assert main(["audit", str(source)]) == 0
        assert len(calls) == 2
        assert buffer.getvalue() == "".join(calls).replace("\n", "\r\n").encode("utf-8")
    assert "(exit 0)" in capsys.readouterr().out


class ProcessTerminalBuffer(io.RawIOBase):
    def __init__(self) -> None:
        super().__init__()
        self.observed = bytearray()

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return True

    def write(self, data) -> int:
        self.observed.extend(data)
        return len(data)


@pytest.mark.parametrize("mode", ["machine", "raw", "help", "quiet"])
def test_console_commands_without_progress_do_not_reconfigure_terminal(
    tmp_path, capsys, monkeypatch, mode
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    output = tmp_path / "copy.fodt"
    arguments = {
        "machine": ["--json", "example", "copy", str(output)],
        "raw": ["audit", str(source), "--sarif", "-", "--source-root", str(tmp_path)],
        "help": ["audit", "--help"],
        "quiet": ["audit", str(source), "--quiet"],
    }[mode]

    def unexpected_reconfigure(**_kwargs):
        pytest.fail("A no-progress command must never reconfigure stderr.")

    raw = ProcessTerminalBuffer()
    with (
        io.TextIOWrapper(io.BufferedWriter(raw), encoding="utf-8") as terminal,
        monkeypatch.context() as environment,
    ):
        environment.setattr(sys, "stderr", terminal)
        environment.setattr(sys, "__stderr__", terminal)
        environment.setattr(sys, "argv", ["odfa11y", *arguments])
        environment.setattr(terminal, "reconfigure", unexpected_reconfigure)
        assert console_main() == 0
    assert not raw.observed
    assert capsys.readouterr().out


def test_failed_progress_configuration_keeps_stderr_usable(tmp_path, capsys, monkeypatch) -> None:
    source = tmp_path / "not-a-document.txt"
    source.write_text("An ordinary non-document fixture.", encoding="utf-8")
    raw = ProcessTerminalBuffer()
    calls = []

    def refuse_configuration(*, write_through):
        calls.append(write_through)
        message = "Controlled terminal configuration failure."
        raise OSError(message)

    with (
        io.TextIOWrapper(io.BufferedWriter(raw), encoding="utf-8") as terminal,
        monkeypatch.context() as environment,
    ):
        environment.setattr(sys, "stderr", terminal)
        environment.setattr(sys, "__stderr__", terminal)
        environment.setattr(sys, "argv", ["odfa11y", "audit", str(source)])
        environment.setattr(terminal, "reconfigure", refuse_configuration)
        assert console_main() == 2
    assert calls == [True]
    assert b"Progress:" not in raw.observed
    assert b"error:" in raw.observed
    assert "Audit found errors" in capsys.readouterr().out


@pytest.mark.parametrize("interrupted", [False, True])
def test_console_handles_progress_restoration_stop_before_result(
    tmp_path, capsys, monkeypatch, interrupted
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    raw = ProcessTerminalBuffer()
    calls = []
    with io.TextIOWrapper(io.BufferedWriter(raw), encoding="utf-8-sig") as terminal:
        reconfigure = terminal.reconfigure

        def restore_with_fault(*, write_through):
            calls.append(write_through)
            if not write_through:
                if interrupted:
                    raise KeyboardInterrupt
                message = "Controlled terminal restore failure."
                raise OSError(message)
            reconfigure(write_through=write_through)

        with monkeypatch.context() as environment:
            environment.setattr(sys, "stderr", terminal)
            environment.setattr(sys, "__stderr__", terminal)
            environment.setattr(sys, "argv", ["odfa11y", "audit", str(source)])
            environment.setattr(terminal, "reconfigure", restore_with_fault)
            assert console_main() == 3
        assert terminal.isatty()
        assert "write" not in vars(terminal.buffer)
    assert not capsys.readouterr().out
    assert calls == [True, False]
    assert raw.observed.count(codecs.BOM_UTF8) == 1
    text = raw.observed.decode("utf-8-sig")
    assert text.count("Progress:") == 2
    expected = (
        "Response preparation interrupted." if interrupted else "Response preparation failed."
    )
    assert expected in text


@pytest.mark.parametrize("flushed", [False, True])
def test_console_terminal_keeps_the_started_encoder_and_flushes_startup_first(
    tmp_path, capsys, monkeypatch, flushed
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    observed = bytearray()

    class TerminalSink(io.RawIOBase):
        def writable(self) -> bool:
            return True

        def isatty(self) -> bool:
            return True

        def write(self, data) -> int:
            observed.extend(data)
            return len(data)

    buffer = io.BufferedWriter(TerminalSink())
    with io.TextIOWrapper(buffer, encoding="utf-8-sig", newline="\r\n") as terminal:
        terminal.write("startup\n")
        if flushed:
            terminal.flush()
        with monkeypatch.context() as environment:
            environment.setattr(sys, "stderr", terminal)
            environment.setattr(sys, "__stderr__", terminal)
            environment.setattr(sys, "argv", ["odfa11y", "audit", str(source)])
            assert console_main() == 0
        assert not terminal.write_through
        assert "write" not in vars(buffer)
    assert "(exit 0)" in capsys.readouterr().out
    assert observed.count(codecs.BOM_UTF8) == 1
    assert observed.decode("utf-8-sig").startswith("startup\r\nProgress:")
    assert observed.count(b"\r\n") == 3


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_console_terminal_owns_encoding_and_does_not_replay_interrupted_progress(
    tmp_path, capsys, monkeypatch, encoding
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    writes = []
    observed = bytearray()

    class InterruptedTerminal(io.RawIOBase):
        def writable(self) -> bool:
            return True

        def isatty(self) -> bool:
            return True

        def write(self, data) -> int:
            data = bytes(data)
            writes.append(data)
            if len(writes) == 1:
                observed.extend(data[:12])
                raise KeyboardInterrupt
            observed.extend(data)
            return len(data)

    with io.TextIOWrapper(
        io.BufferedWriter(InterruptedTerminal()), encoding=encoding, line_buffering=True
    ) as terminal:
        with monkeypatch.context() as environment:
            environment.setattr(sys, "stderr", terminal)
            environment.setattr(sys, "__stderr__", terminal)
            environment.setattr(sys, "argv", ["odfa11y", "audit", str(source)])
            assert console_main() == 3
        assert terminal.isatty()
    assert not capsys.readouterr().out
    assert len(writes) == 2
    assert writes[0].decode(encoding).startswith("Progress:")
    assert observed.count(codecs.BOM_UTF8) == (encoding == "utf-8-sig")
    prefix = writes[0][:12].decode(encoding)
    normalized = observed.decode(encoding).replace("\r\n", "\n")
    assert normalized == prefix + "\nerror: Command interrupted.\n"


def test_failed_progress_delivery_abandons_stderr_without_stopping_audit(
    tmp_path, capsys, monkeypatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    terminal = FailedTerminal()
    attempts = []

    def failed_write(text):
        attempts.append(text)
        raise BrokenPipeError

    monkeypatch.setattr(terminal, "write", failed_write)
    monkeypatch.setattr(sys, "stderr", terminal)
    assert main(["audit", str(source)]) == 0
    assert len(attempts) == 1
    assert attempts[0].startswith("Progress:")
    assert capsys.readouterr().out.startswith("Audit completed")


def test_real_interruption_during_progress_delivery_propagates(monkeypatch) -> None:
    def interrupt(_value: str) -> int:
        raise KeyboardInterrupt

    terminal = Terminal()
    monkeypatch.setattr(terminal, "write", interrupt)
    monkeypatch.setattr(sys, "stderr", terminal)
    callback = progress_callback("text")
    assert callback is not None
    with pytest.raises(KeyboardInterrupt):
        callback(ProgressEvent(Step.AUDIT_DOCUMENT, StepState.RUNNING))
