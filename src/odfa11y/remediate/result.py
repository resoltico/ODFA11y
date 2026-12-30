# SPDX-License-Identifier: AGPL-3.0-only
"""What a remediation run reports back."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal
lazy from pathlib import Path

from odfa11y.contracts import JsonProperty, record_dict
from odfa11y.decisions.edit import Outcome, Status
from odfa11y.errors import Failure
from odfa11y.status import OutcomeKind
lazy from odfa11y.contracts import JsonObject
lazy from odfa11y.decisions import Decision
lazy from odfa11y.remediate.schema_assurance import SchemaTransition
lazy from odfa11y.remediate.violations import ViolationKind
lazy from odfa11y.report import Finding, Report
lazy from odfa11y.targets import TargetPath


@dataclass(frozen=True, slots=True)
class SchemaCheck:
    """Public projection of the schema observation and its derived status."""

    version: str | None
    before_count: int | None
    after_count: int | None
    new_count: int | None
    unlocated_count: int | None
    status: Literal["passed", "failed", "skipped"]

    def as_dict(self) -> JsonObject:
        """Serialize schema assurance independently of human-readable prose.

        Returns
        -------
        JsonObject
            Version, status and violation counts.

        """
        return record_dict(self)


@dataclass(frozen=True, slots=True)
class Violation:
    """One failed preservation, outcome, identity or schema guard."""

    kind: ViolationKind
    message: str
    kind_id: str | None = None
    target: str | None = None


@dataclass(frozen=True, slots=True)
class UnansweredReview:
    """An inert answer block and any warning about its stale source target."""

    kind_id: str
    target: TargetPath | None
    stale: bool
    reason: str | None = None
    declined: bool = False


@dataclass(frozen=True, slots=True)
class DecisionPrediction:
    """Findings resolved by an answer and related findings remaining in the candidate."""

    kind_id: str
    target: TargetPath | None
    resolved: tuple[Finding, ...]
    remaining: tuple[Finding, ...]


class PublicationState(StrEnum):
    PUBLISHED = "published"
    NOT_PUBLISHED = "not-published"
    DURABILITY_UNCONFIRMED = "durability-unconfirmed"
    COMMITTED_SECONDARY_FAILURE = "committed-secondary-failure"
    SEALED_CANDIDATE = "sealed-candidate"
    PREVIEW = "preview"
    REFUSED = "refused"

    @property
    def meaning(self) -> str:
        return {
            self.PUBLISHED: "The verified candidate was written to the selected output.",
            self.NOT_PUBLISHED: "The guarded edits were available, but output was not committed.",
            self.DURABILITY_UNCONFIRMED: (
                "The candidate was committed, but its durability could not be confirmed."
            ),
            self.COMMITTED_SECONDARY_FAILURE: (
                "The candidate was committed before a secondary failure."
            ),
            self.SEALED_CANDIDATE: "The verified candidate was included in sealed run evidence.",
            self.PREVIEW: "The verified candidate is a preview and was not published.",
            self.REFUSED: "A required guard refused the candidate before publication.",
        }[self]


@dataclass(frozen=True, slots=True)
class RemediationResult:
    """The observed edits, guards and publication for this remediation request."""

    _source: Path
    _destination: Path | None
    outcomes: tuple[Outcome, ...]
    _schema: SchemaTransition
    schema_version: Literal[4] = field(default=4, init=False)
    intent: Literal["preview", "publish", "evidence"] = "preview"
    publication: PublicationState = PublicationState.REFUSED
    output_failure: Failure | None = None
    violations: tuple[Violation, ...] = ()
    decisions: tuple[Decision, ...] = ()
    predictions: tuple[DecisionPrediction, ...] = ()
    candidate: Report | None = None
    unanswered: tuple[UnansweredReview, ...] = ()

    @JsonProperty
    def schema(self) -> SchemaCheck:
        change = self._schema.change
        candidate = change.candidate
        return SchemaCheck(
            candidate.version if candidate else None,
            self._schema.source.count,
            candidate.count if candidate else None,
            change.new_count,
            candidate.unlocated if candidate else None,
            change.status,
        )

    @property
    def published(self) -> bool:
        return self.publication in {
            PublicationState.PUBLISHED,
            PublicationState.DURABILITY_UNCONFIRMED,
            PublicationState.COMMITTED_SECONDARY_FAILURE,
        }

    @JsonProperty
    def changed(self) -> bool:
        """Whether any operation changed the document."""
        return any(outcome.status is Status.APPLIED for outcome in self.outcomes)

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Whether the requested checks succeeded, including valid unpublished previews."""
        if self.output_failure is not None:
            return self.output_failure.outcome_kind
        return (
            OutcomeKind.PASSED
            if not self.violations and self.publication is not PublicationState.REFUSED
            else OutcomeKind.ERRORS
        )

    def as_dict(self) -> JsonObject:
        """Serialize typed remediation outcomes and schema assurance.

        Returns
        -------
        JsonObject
            Basenames, operations, outcomes and structured schema assurance.

        """
        return record_dict(self)

    @property
    def source(self) -> Path:
        return self._source

    @property
    def destination(self) -> Path | None:
        return self._destination

    @JsonProperty
    def source_name(self) -> str:
        return self._source.name

    @JsonProperty
    def destination_name(self) -> str | None:
        return self._destination.name if self._destination is not None else None
