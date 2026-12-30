# SPDX-License-Identifier: AGPL-3.0-only
"""The CLI envelope and the single command-response writer."""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import odfa11y as api

from . import writer
from .exit_codes import command_exit
from .parser import CLI_CONTRACT
from .text import display_text, remedy_hint, terminal_text

SCHEMA_VERSION = 1
CAPABILITIES = {
    "sarif": "sarif-stdout/1",
    "evidence": "detached-evidence/2",
    "batch": "batch-summary/3",
}


@dataclass(frozen=True, slots=True)
class Response:
    outcome: api.OutcomeKind
    payload: Any = None
    text: Callable[[], str] | None = None
    diagnostic: Callable[[], str] | None = None
    raw: str | None = None

    def write(self, *, machine: bool, command: str, width: int | None = None) -> int:
        if machine:
            envelope("result", command=command, outcome_kind=self.outcome, payload=self.payload)
        elif self.raw is not None:
            writer.utf8(self.raw)
        else:
            if self.text:
                writer.out(
                    display_text(self.text(), width, encoding=getattr(sys.stdout, "encoding", None))
                )
            if self.diagnostic:
                diagnostic = self.diagnostic()
                if diagnostic:
                    writer.err(
                        display_text(
                            diagnostic, width, encoding=getattr(sys.stderr, "encoding", None)
                        )
                    )
        return command_exit(self.outcome)


def _scalars(value: Any) -> Any:
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8")
    if isinstance(value, dict):
        return {_scalars(key): _scalars(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_scalars(item) for item in value]
    return value


def envelope(kind: str, **fields: Any) -> None:
    value = {"schema_version": SCHEMA_VERSION, "kind": kind, **fields}
    writer.utf8(api.render_json(_scalars(value)) + "\n")


def version() -> dict[str, Any]:
    return {"version": api.__version__, "cli_contract": CLI_CONTRACT, "capabilities": CAPABILITIES}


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
        serialized = api.invocation_failure(error).as_dict()
        envelope(
            "invocation-error",
            command=command,
            outcome_kind=error.outcome_kind,
            failure=serialized["error"],
        )
    else:
        if usage:
            writer.err(usage, end="")
        writer.err(
            display_text(failure_text(error), width, encoding=getattr(sys.stderr, "encoding", None))
        )
    return command_exit(error.outcome_kind)
