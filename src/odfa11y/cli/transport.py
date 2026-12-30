# SPDX-License-Identifier: AGPL-3.0-only
"""The CLI envelope and the single command-response writer."""

import json
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from odfa11y import api

from . import writer
from .exit_codes import command_exit
from .parser import CLI_CONTRACT
from .text import display_text, remedy_hint, terminal_text

SCHEMA_VERSION = 3
DISCOVERY_VERSION = 1
_CAPABILITY_NAME = r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*"
CAPABILITY_NAME_PATTERN = _CAPABILITY_NAME + r"(?![\s\S])"
CAPABILITY_MARKER_PATTERN = _CAPABILITY_NAME + r"/[1-9][0-9]*(?![\s\S])"
CAPABILITIES = {
    "audit": "audit-result/3",
    "sarif": "sarif-stdout/2",
    "evidence": "detached-evidence/4",
    "batch": f"batch-result/{api.BATCH_RESULT_VERSION}",
}

type Publications = dict[str, api.CommitObservation]


@dataclass(frozen=True, slots=True)
class Response:
    outcome: api.OutcomeKind
    payload: Callable[[], dict[str, Any]] | None = None
    text: Callable[[], str] | None = None
    diagnostic: Callable[[], str] | None = None
    raw: bytes | None = None
    publications: Publications = field(default_factory=dict)
    plain_text_fallback: bool = False

    def write(self, *, machine: bool, command: str | None, width: int | None = None) -> int:
        if machine:

            def fields() -> dict[str, Any]:
                if self.payload is None:
                    message = "A parsed machine command has no result payload."
                    raise RuntimeError(message)
                return {
                    "outcome_kind": self.outcome,
                    "publications": self.publications,
                    "payload": result_facts(self.payload()),
                }

            if not envelope("result", fields, command=command, publications=self.publications):
                return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
        elif not self._write_human(width):
            return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
        return command_exit(self.outcome)

    def _write_human(self, width: int | None) -> bool:
        stopped = writer.stopped_operation()
        try:
            writer.finish_progress()
            writer.check_response(stopped=stopped)
            text = (
                _layout_human(self.text(), width, stderr=False, fallback=self.plain_text_fallback)
                if self.raw is None and self.text is not None
                else None
            )
            diagnostic_text, diagnostic_ready = self._prepare_diagnostic(width)
            writer.check_response(stopped=stopped)
        except (Exception, KeyboardInterrupt) as error:
            message = (
                "Response preparation interrupted."
                if isinstance(error, KeyboardInterrupt)
                else "Response preparation failed."
            )
            _human_transport_failure(message, self.publications, width)
            return False

        # A delivery failure can follow a partial write. Keep diagnostics off stdout.
        try:
            with writer.bounded_output(enabled=stopped):
                if self.raw:
                    writer.utf8(self.raw)
                if text is not None:
                    writer.out(text)
                if diagnostic_text is not None:
                    writer.check_response(stopped=stopped)
                    writer.err(diagnostic_text, flush=True)
        except (Exception, KeyboardInterrupt) as error:
            message = (
                "Response delivery interrupted."
                if isinstance(error, api.Cancelled)
                else "Response delivery failed."
            )
            _human_transport_failure(message, self.publications, width)
            return False
        return diagnostic_ready

    def _prepare_diagnostic(self, width: int | None) -> tuple[str | None, bool]:
        try:
            diagnostic = self.diagnostic() if self.diagnostic is not None else ""
            if diagnostic:
                return _layout_human(diagnostic, width, stderr=True, fallback=True), True
        except Exception:
            return _publication_diagnostic(
                "Response diagnostic preparation failed.", self.publications
            ), False
        return None, True


def human_notice(
    outcome: api.OutcomeKind,
    text: Callable[[], str],
    *,
    width: int | None = None,
    stderr: bool = False,
) -> int:
    """Deliver help, version text or an invocation refusal through the response boundary."""
    return Response(
        outcome,
        text=None if stderr else text,
        diagnostic=text if stderr else None,
        plain_text_fallback=True,
    ).write(machine=False, command=None, width=width)


def result_facts(result: dict[str, Any]) -> dict[str, Any]:
    """Leave the invocation verdict to its envelope."""
    return {key: value for key, value in result.items() if key != "outcome_kind"}


def _layout_human(text: str, width: int | None, *, stderr: bool, fallback: bool = False) -> str:
    stream = sys.stderr if stderr else sys.stdout
    encoding = getattr(stream, "encoding", None)
    text = text.removesuffix("\n")
    try:
        return display_text(text, width, encoding=encoding)
    except Exception:
        if not fallback:
            raise
        return text.encode(encoding, "backslashreplace").decode(encoding) if encoding else text


def _verify_publications(publications: Publications) -> bool:
    return any(
        state in {api.CommitObservation.COMMITTED, api.CommitObservation.UNKNOWN}
        for state in publications.values()
    )


def _publication_diagnostic(message: str, publications: Publications) -> str:
    lines = [message]
    for state, label in (
        (api.CommitObservation.COMMITTED, "Committed outputs"),
        (api.CommitObservation.UNKNOWN, "Outputs with unknown commit state"),
    ):
        if roles := sorted(role for role, observed in publications.items() if observed == state):
            lines.append(f"{label}: {', '.join(roles)}.")
    if _verify_publications(publications):
        lines.append("Verify output state before retrying.")
    return "\n".join(lines)


def _human_transport_failure(message: str, publications: Publications, width: int | None) -> None:
    """Best-effort response failure using only the already observed output state."""
    with suppress(Exception, KeyboardInterrupt):
        diagnostic = _publication_diagnostic(message, publications)
        with suppress(Exception, KeyboardInterrupt):
            diagnostic = _layout_human(diagnostic, width, stderr=True)
        with writer.bounded_output():
            writer.err(diagnostic, flush=True)


def _scalars(value: Any) -> Any:
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8")
    if isinstance(value, dict):
        return {_scalars(key): _scalars(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_scalars(item) for item in value]
    return value


def _encode(value: dict[str, Any]) -> bytes:
    text = json.dumps(
        _scalars(value), ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2
    )
    return (text + "\n").encode("utf-8")


def _internal_failure(command: str | None, publications: Publications | None) -> bytes:
    # Only static vocabulary and already established command/output facts are available.
    effects = (
        publications if publications is not None else {"operation": api.CommitObservation.UNKNOWN}
    )
    value = {
        "schema_version": SCHEMA_VERSION,
        "kind": "internal-failure",
        "command": command,
        "outcome_kind": api.OutcomeKind.EXECUTION_FAILURE,
        "publications": effects,
        "next_action": api.RemedyAction.VERIFY_OUTPUT.value
        if _verify_publications(effects)
        else None,
    }
    return (json.JSONEncoder(ensure_ascii=True).encode(value) + "\n").encode("ascii")


def internal_error(command: str | None) -> int:
    with writer.bounded_output():
        writer.utf8(_internal_failure(command, None))
    return command_exit(api.OutcomeKind.EXECUTION_FAILURE)


def envelope(
    kind: str,
    fields: Callable[[], dict[str, Any]],
    *,
    command: str | None = None,
    publications: Publications | None = None,
) -> bool:
    """Stage a UTF-8 frame before its one write. Return whether encoding succeeded."""
    return _write_frame(
        lambda: {"schema_version": SCHEMA_VERSION, "kind": kind, "command": command, **fields()},
        command=command,
        publications=publications,
    )


def _write_frame(
    fields: Callable[[], dict[str, Any]],
    *,
    command: str | None = None,
    publications: Publications | None = None,
) -> bool:
    stopped = writer.stopped_operation()
    try:
        writer.finish_progress()
        writer.check_response(stopped=stopped)
        data = _encode(fields())
        writer.check_response(stopped=stopped)
    except Exception, KeyboardInterrupt:
        try:
            with writer.bounded_output(enabled=writer.stopped_operation()):
                writer.utf8(_internal_failure(command, publications))
        except writer.OutputUnavailable, api.Cancelled:
            if writer.stopped_operation():
                _human_transport_failure("Response delivery failed.", publications or {}, None)
        return False
    try:
        with writer.bounded_output(enabled=stopped):
            writer.utf8(data)
    except (writer.OutputUnavailable, api.Cancelled) as error:
        if writer.stopped_operation():
            _human_transport_failure(
                "Response delivery interrupted."
                if isinstance(error, api.Cancelled)
                else "Response delivery failed.",
                publications or {},
                None,
            )
        return False
    return True


def write_version() -> bool:
    """Emit the independent capability-discovery frame on successful encoding."""
    return _write_frame(
        lambda: {
            "schema_version": DISCOVERY_VERSION,
            "kind": "version",
            "version": api.__version__,
            "cli_contract": CLI_CONTRACT,
            "capabilities": CAPABILITIES,
        }
    )


def failure_text(error: api.OdfA11yError) -> str:
    failure = error.as_record()
    lines = ["error: " + terminal_text(failure.message)]
    lines.extend("  - " + terminal_text(problem) for problem in failure.problems)
    if failure.details:
        lines.append(terminal_text(failure.details))
    if isinstance(failure, api.ReviewAssessmentFailure):
        lines.append("Next: " + terminal_text(failure.action))
    elif failure.remedy:
        lines.append(remedy_hint(failure.remedy))
    return "\n".join(lines)


def invocation_error(
    error: api.OdfA11yError,
    *,
    machine: bool,
    command: str | None,
    usage: Callable[[], str] | None = None,
    width: int | None = None,
) -> int:
    if machine:

        def fields() -> dict[str, Any]:
            failure = api.invocation_failure(error).as_dict()["error"]
            if not isinstance(failure, dict):
                message = "A serialized invocation error must be an object."
                raise TypeError(message)
            return {"outcome_kind": error.outcome_kind, "failure": result_facts(failure)}

        if not envelope("invocation-error", fields, command=command):
            return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
    else:

        def notice() -> str:
            prefix = ""
            if usage is not None:
                with suppress(Exception):
                    prefix = usage()
            return prefix + failure_text(error)

        return human_notice(error.outcome_kind, notice, width=width, stderr=True)
    return command_exit(error.outcome_kind)
