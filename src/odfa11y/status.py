# SPDX-License-Identifier: AGPL-3.0-only
"""status vocabulary."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar, Literal, Protocol

from odfa11y.contracts import JsonProperty
from odfa11y.errors import Failure, InvalidOption, OdfA11yError
from odfa11y.outcomes import OUTCOME_PRECEDENCE, OutcomeKind, combine_statuses
from odfa11y.progress import Stage


def failure_status(error: BaseException) -> OutcomeKind:
    """Classify an expected input error separately from execution failure.

    Returns
    -------
    OutcomeKind
        Usage error for invalid arguments/plans, execution failure otherwise.

    """
    return OutcomeKind(getattr(error, "outcome_kind", OutcomeKind.EXECUTION_FAILURE))


class CommitObservation(StrEnum):
    """Path-free observation of the visibility of one requested output."""

    COMMITTED = "committed"
    UNPUBLISHED = "unpublished"
    UNKNOWN = "unknown"
    NOT_REQUESTED = "not-requested"
    NO_IMAGES = "no-images"

    @property
    def meaning(self) -> str:
        """Describe what is known about the requested output."""
        return {
            self.COMMITTED: "The output was committed.",
            self.UNPUBLISHED: "The operation left the requested output unpublished.",
            self.UNKNOWN: "The operation could not establish publication.",
            self.NOT_REQUESTED: "The operation had no request for this output.",
            self.NO_IMAGES: "The comparison produced no difference images.",
        }[self]


class Profile(StrEnum):
    """The ordered assurance level selected for a run."""

    SOURCE = "source"
    PDF = "pdf"
    PRODUCTION = "production"

    @property
    def label(self) -> str:
        return {
            self.SOURCE: "Source profile",
            self.PDF: "PDF profile",
            self.PRODUCTION: "Production profile",
        }[self]

    @property
    def level(self) -> int:
        return tuple(type(self)).index(self)

    @property
    def meaning(self) -> str:
        return {
            self.SOURCE: "Inspect and remediate the OpenDocument source without native export.",
            self.PDF: "Inspect source, native PDF export and fidelity without requiring veraPDF.",
            self.PRODUCTION: "Include independent PDF validation for publication evidence.",
        }[self]

    @classmethod
    def parse(cls, name: str) -> Profile:
        try:
            return cls(name)
        except ValueError as error:
            message = f"Unknown profile {name!r}; select source, pdf or production."
            raise InvalidOption(message) from error

    def __lt__(self, other: str) -> bool:
        if not isinstance(other, Profile):
            return NotImplemented
        return self.level < other.level

    def __le__(self, other: str) -> bool:
        if not isinstance(other, Profile):
            return NotImplemented
        return self.level <= other.level

    def __gt__(self, other: str) -> bool:
        if not isinstance(other, Profile):
            return NotImplemented
        return self.level > other.level

    def __ge__(self, other: str) -> bool:
        if not isinstance(other, Profile):
            return NotImplemented
        return self.level >= other.level


class WarningPolicy(StrEnum):
    """The independently selected treatment of warning findings."""

    REVIEW = "review"
    STRICT = "strict"

    @property
    def meaning(self) -> str:
        return {
            self.REVIEW: "Keep warnings as advisory observations for human review.",
            self.STRICT: "Reject warning findings as well as errors.",
        }[self]

    @property
    def strict(self) -> bool:
        return self is self.STRICT


class StageCompletion(StrEnum):
    """Whether the stage executed, independent of its acceptance decision."""

    COMPLETED = "completed"
    REFUSED = "refused"
    CRASHED = "crashed"
    SKIPPED = "skipped"
    NOT_APPLICABLE = "not-applicable"

    @property
    def meaning(self) -> str:
        return {
            self.COMPLETED: "The stage completed and its acceptance can be considered.",
            self.REFUSED: "A prerequisite or workflow guard prevented stage execution.",
            self.CRASHED: "An execution failure prevented stage completion.",
            self.SKIPPED: "The selected run did not execute this stage.",
            self.NOT_APPLICABLE: "The document has no applicable capability for this stage.",
        }[self]

    @property
    def label(self) -> str:
        return {
            self.COMPLETED: "Completed",
            self.REFUSED: "Refused",
            self.CRASHED: "Execution failed",
            self.SKIPPED: "Skipped",
            self.NOT_APPLICABLE: "Inapplicable",
        }[self]

    @classmethod
    def failed(cls, outcome: OutcomeKind) -> StageCompletion:
        return cls.CRASHED if outcome is OutcomeKind.EXECUTION_FAILURE else cls.REFUSED


class StageGate(StrEnum):
    """Acceptance of the completed stage's observations."""

    ACCEPTED = "accepted"
    BLOCKED = "blocked"
    UNMEASURED = "unmeasured"

    @property
    def meaning(self) -> str:
        return {
            self.ACCEPTED: "The stage satisfied its automated acceptance rule.",
            self.BLOCKED: "The stage observations did not satisfy automatic acceptance.",
            self.UNMEASURED: "The stage makes no acceptance determination.",
        }[self]

    @property
    def label(self) -> str:
        return {
            self.ACCEPTED: "Accepted",
            self.BLOCKED: "Blocked",
            self.UNMEASURED: "Unmeasured",
        }[self]

    @classmethod
    def for_stage(cls, name: Stage, completion: StageCompletion, *, blocked: bool) -> StageGate:
        if completion is not StageCompletion.COMPLETED:
            return cls.UNMEASURED
        if blocked:
            return cls.BLOCKED
        if name is Stage.AUDIT_SOURCE:
            return cls.UNMEASURED
        return cls.ACCEPTED


class GateReport(Protocol):
    """Measurements an outcome needs from its producer-owned report type."""

    @property
    def error_count(self) -> int: ...

    @property
    def warning_count(self) -> int: ...


def gate_status(report: GateReport, strict: bool) -> OutcomeKind:
    if report.error_count:
        return OutcomeKind.ERRORS
    if strict and report.warning_count:
        return OutcomeKind.STRICT_WARNINGS
    return OutcomeKind.PASSED


@dataclass(frozen=True, slots=True)
class Passed[R: GateReport]:
    """The stage completed and supplied its declared artifacts."""

    report: R | None = None
    status: Literal["passed"] = field(default="passed", init=False)
    blocks_dependants: ClassVar[bool] = False

    def outcome_kind(self, strict: bool = False) -> OutcomeKind:
        return OutcomeKind.PASSED


@dataclass(frozen=True, slots=True)
class GateFailed[R: GateReport]:
    """The stage produced evidence containing findings rejected by the selected policy."""

    report: R
    status: Literal["gate-failed"] = field(default="gate-failed", init=False)
    blocks_dependants: ClassVar[bool] = False

    def outcome_kind(self, strict: bool = False) -> OutcomeKind:
        return gate_status(self.report, strict)


@dataclass(frozen=True, slots=True)
class Refused:
    """A source, plan or output policy prevented the stage from producing its artifact."""

    _error: OdfA11yError
    status: Literal["refused"] = field(default="refused", init=False)
    blocks_dependants: ClassVar[bool] = True

    @property
    def error(self) -> OdfA11yError:
        return self._error

    @JsonProperty
    def failure(self) -> Failure:
        return self._error.as_record()

    def outcome_kind(self, strict: bool = False) -> OutcomeKind:
        return self.error.outcome_kind


@dataclass(frozen=True, slots=True)
class Crashed:
    """An execution or operating-system failure prevented the stage from completing."""

    _error: OdfA11yError
    status: Literal["crashed"] = field(default="crashed", init=False)
    blocks_dependants: ClassVar[bool] = True

    @property
    def error(self) -> OdfA11yError:
        return self._error

    @JsonProperty
    def failure(self) -> Failure:
        return self._error.as_record()

    def outcome_kind(self, strict: bool = False) -> OutcomeKind:
        return OutcomeKind.EXECUTION_FAILURE


class SkipReason(StrEnum):
    """Why the stage has no eligible invocation."""

    MISSING_INPUT = "missing-input"
    PROFILE = "profile"

    @property
    def meaning(self) -> str:
        return {
            self.MISSING_INPUT: "A preceding stage did not produce an input this stage requires.",
            self.PROFILE: "The selected profile does not require this stage.",
        }[self]


@dataclass(frozen=True, slots=True)
class Skipped:
    """The stage did not run because its required inputs or profile were absent."""

    reason: SkipReason
    stage: Stage | None = None
    status: Literal["skipped"] = field(default="skipped", init=False)
    blocks_dependants: ClassVar[bool] = True

    def outcome_kind(self, strict: bool = False) -> OutcomeKind:
        return OutcomeKind.PASSED


@dataclass(frozen=True, slots=True)
class NotApplicable:
    """The document family has no artifact or capability for this stage."""

    reason: str
    status: Literal["not-applicable"] = field(default="not-applicable", init=False)
    blocks_dependants: ClassVar[bool] = True

    def outcome_kind(self, strict: bool = False) -> OutcomeKind:
        return OutcomeKind.PASSED


type StageOutcome[R: GateReport] = (
    Passed[R] | GateFailed[R] | Refused | Crashed | Skipped | NotApplicable
)

__all__ = [
    "OUTCOME_PRECEDENCE",
    "Crashed",
    "GateFailed",
    "NotApplicable",
    "OutcomeKind",
    "Passed",
    "Profile",
    "Refused",
    "SkipReason",
    "Skipped",
    "StageOutcome",
    "combine_statuses",
    "failure_status",
    "gate_outcome",
]


def gate_outcome[R: GateReport](report: R, *, strict: bool) -> Passed[R] | GateFailed[R]:
    """Classify report findings under the selected acceptance policy."""
    return GateFailed(report) if gate_status(report, strict) else Passed(report)
