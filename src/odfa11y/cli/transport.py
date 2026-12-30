# SPDX-License-Identifier: AGPL-3.0-only
"""The CLI envelope and the single command-response writer."""

import json
import sys
from collections.abc import Callable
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

    def write(self, *, machine: bool, command: str, width: int | None = None) -> int:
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
        elif self.raw is not None:
            if self.raw:
                writer.utf8(self.raw)
            self._diagnose(width)
        else:
            if self.text:
                write_human(self.text(), width)
            self._diagnose(width)
        return command_exit(self.outcome)

    def _diagnose(self, width: int | None) -> None:
        if self.diagnostic and (diagnostic := self.diagnostic()):
            write_human(diagnostic, width, stderr=True)


def result_facts(result: dict[str, Any]) -> dict[str, Any]:
    """Leave the invocation verdict to its envelope."""
    return {key: value for key, value in result.items() if key != "outcome_kind"}


def write_human(text: str, width: int | None = None, *, stderr: bool = False) -> None:
    stream = sys.stderr if stderr else sys.stdout
    render = writer.err if stderr else writer.out
    render(display_text(text.removesuffix("\n"), width, encoding=getattr(stream, "encoding", None)))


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
    needs_verification = any(
        state in {api.CommitObservation.COMMITTED, api.CommitObservation.UNKNOWN}
        for state in effects.values()
    )
    value = {
        "schema_version": SCHEMA_VERSION,
        "kind": "internal-failure",
        "command": command,
        "outcome_kind": api.OutcomeKind.EXECUTION_FAILURE,
        "publications": effects,
        "next_action": api.RemedyAction.VERIFY_OUTPUT.value if needs_verification else None,
    }
    return (json.JSONEncoder(ensure_ascii=True).encode(value) + "\n").encode("ascii")


def internal_error(command: str | None) -> int:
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
    try:
        data = _encode(fields())
    except Exception, KeyboardInterrupt:
        writer.utf8(_internal_failure(command, publications))
        return False
    writer.utf8(data)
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
    usage: str = "",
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
        write_human(usage + failure_text(error), width, stderr=True)
    return command_exit(error.outcome_kind)
