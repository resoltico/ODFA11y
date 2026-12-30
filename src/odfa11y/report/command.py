# SPDX-License-Identifier: AGPL-3.0-only
"""Structured invocation failures for the JSON and SARIF command adapters."""

from dataclasses import dataclass, field, replace
from typing import Literal

from odfa11y.contracts import JsonObject, record_dict
from odfa11y.errors import Failure, OdfA11yError, ReviewAssessmentFailure
from odfa11y.report.sarif import SCHEMA_URI, redacted_failure_message, sarif_failure


@dataclass(frozen=True, slots=True)
class InvocationFailure:
    """A command failure without an input or a completed result."""

    error: ReviewAssessmentFailure | Failure
    schema_version: Literal[3] = field(default=3, init=False)
    kind: Literal["invocation-failure"] = field(default="invocation-failure", init=False)

    def as_dict(self) -> JsonObject:
        return record_dict(self)

    def as_sarif(self, *, exit_code: int) -> JsonObject:
        """Render the failure with the adapter-selected process exit number."""
        failure = self.error
        return {
            "$schema": SCHEMA_URI,
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {"driver": {"name": "ODFA11y"}},
                    "results": [],
                    "invocations": [
                        {
                            "executionSuccessful": False,
                            "exitCode": exit_code,
                            "toolExecutionNotifications": [
                                {
                                    "level": "error",
                                    "descriptor": {"id": failure.code},
                                    "message": {"text": failure.message},
                                }
                            ],
                        }
                    ],
                }
            ],
        }


def invocation_failure(error: OdfA11yError) -> InvocationFailure:
    failure = sarif_failure(error)
    return InvocationFailure(
        replace(failure, problems=tuple(map(redacted_failure_message, error.problems)))
    )
