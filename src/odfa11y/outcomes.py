# SPDX-License-Identifier: AGPL-3.0-only
"""Outcome meanings and their precedence."""

from collections.abc import Iterable
from enum import StrEnum


class OutcomeKind(StrEnum):
    """Typed outcomes independent of the command protocol."""

    PASSED = "passed"
    STRICT_WARNINGS = "strict-warnings"
    ERRORS = "errors"
    EXECUTION_FAILURE = "execution-failure"
    USAGE_ERROR = "usage-error"

    def __bool__(self) -> bool:
        return self is not self.PASSED

    @property
    def meaning(self) -> str:
        """Return the core-owned meaning of this value."""
        return {
            self.PASSED: (
                "The requested checks completed without findings rejected by the selected policy."
            ),
            self.STRICT_WARNINGS: "Warnings prevent acceptance under the strict policy.",
            self.ERRORS: "Errors or a document refusal prevent acceptance.",
            self.EXECUTION_FAILURE: "A tool or operating-system failure prevented completion.",
            self.USAGE_ERROR: (
                "The options, plan or output destination prevent the requested invocation."
            ),
        }[self]


OUTCOME_PRECEDENCE = (
    OutcomeKind.PASSED,
    OutcomeKind.STRICT_WARNINGS,
    OutcomeKind.ERRORS,
    OutcomeKind.USAGE_ERROR,
    OutcomeKind.EXECUTION_FAILURE,
)


def combine_statuses(statuses: Iterable[OutcomeKind]) -> OutcomeKind:
    """Combine outcomes by explicit precedence."""
    present = frozenset(statuses)
    return next(
        (status for status in reversed(OUTCOME_PRECEDENCE) if status in present), OutcomeKind.PASSED
    )
