# SPDX-License-Identifier: AGPL-3.0-only
"""Structured local invocation failures with safe recovery facts."""

from dataclasses import dataclass, field, replace
from typing import Literal

from odfa11y.contracts import JsonObject, record_dict
from odfa11y.errors import Failure, OdfA11yError, ReviewAssessmentFailure
from odfa11y.evidence.redact import redacted_diagnostic


@dataclass(frozen=True, slots=True)
class InvocationFailure:
    """A command failure without an input or a completed result."""

    error: ReviewAssessmentFailure | Failure
    schema_version: Literal[4] = field(default=4, init=False)
    kind: Literal["invocation-failure"] = field(default="invocation-failure", init=False)

    def as_dict(self) -> JsonObject:
        return record_dict(self)


def invocation_failure(error: OdfA11yError) -> InvocationFailure:
    """Retain local recovery identity without disclosing native or private text."""
    return InvocationFailure(local_failure(error.as_record()))


def local_failure[F: Failure](failure: F) -> F:
    """Keep local machine recovery parameters and omit private diagnostic excerpts."""
    remedy = failure.remedy
    if remedy is not None:
        remedy = replace(
            remedy,
            target=redacted_diagnostic(remedy.target) if remedy.target else None,
            detail=redacted_diagnostic(remedy.detail) if remedy.detail else None,
        )
    return replace(
        failure,
        message=redacted_diagnostic(failure.message),
        problems=tuple(map(redacted_diagnostic, failure.problems)),
        details="",
        remedy=remedy,
    )
