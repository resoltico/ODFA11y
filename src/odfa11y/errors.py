# SPDX-License-Identifier: AGPL-3.0-only
"""Expected failures declare their code, exit status and actionable remedy."""

from dataclasses import dataclass
from enum import StrEnum
from typing import ClassVar, Literal

from odfa11y.outcomes import OutcomeKind


class RemedyAction(StrEnum):
    """Actions a caller can present to recover from a refused operation."""

    CREATE_PLAN = "create-plan"
    REGENERATE_PLAN = "regenerate-plan"
    REBIND_PLAN = "rebind-plan"
    CHOOSE_OUTPUT = "choose-output"
    CHOOSE_DISTINCT_FILE = "choose-distinct-file"
    CHOOSE_EMPTY_DIRECTORY = "choose-empty-directory"
    CHOOSE_BATCH_ROOT = "choose-batch-root"
    REPLACE_REGULAR_FILE = "replace-regular-file"
    RESOLVE_RUN_BLOCKER = "resolve-run-blocker"
    RUN_PRODUCTION = "run-production"
    COMPLETE_PRODUCTION = "complete-production"
    PREPARE_REVIEW = "prepare-review"
    REGENERATE_EVIDENCE = "regenerate-evidence"
    REPAIR_REVIEW = "repair-review"
    REPAIR_ATTACHMENT = "repair-attachment"
    RESOLVE_REJECTED_REVIEW = "resolve-rejected-review"
    VERIFY_OUTPUT = "verify-output"
    RESUME_BATCH = "resume-batch"
    INSTALL_TOOL = "install-tool"
    EDIT_IN_APPLICATION = "edit-in-application"
    EMBED_RESOURCE = "embed-resource"

    @property
    def meaning(self) -> str:
        return {
            self.CREATE_PLAN: "Create a source-bound plan and review its questions.",
            self.REGENERATE_PLAN: "Generate a fresh plan for the source and review its answers.",
            self.REBIND_PLAN: "Create a newly bound plan and review answers that no longer match.",
            self.CHOOSE_OUTPUT: "Choose an available output destination.",
            self.CHOOSE_DISTINCT_FILE: "Choose a destination distinct from the input.",
            self.CHOOSE_EMPTY_DIRECTORY: "Choose an absent or empty output directory.",
            self.CHOOSE_BATCH_ROOT: "Choose a new batch output directory.",
            self.REPLACE_REGULAR_FILE: "Choose a new file or explicitly replace this regular file.",
            self.RESOLVE_RUN_BLOCKER: (
                "Resolve the recorded blocker and run again into a fresh evidence directory."
            ),
            self.RUN_PRODUCTION: "Run with the production profile into a fresh evidence directory.",
            self.COMPLETE_PRODUCTION: (
                "Complete the missing production stages in a fresh evidence directory."
            ),
            self.PREPARE_REVIEW: "Prepare a detached review for the exact candidate.",
            self.REGENERATE_EVIDENCE: (
                "Verify and regenerate the bundle before creating detached records."
            ),
            self.REPAIR_REVIEW: "Prepare and finalize a review for the verified bundle.",
            self.REPAIR_ATTACHMENT: "Check the attachment declaration and report. Verify again.",
            self.RESOLVE_REJECTED_REVIEW: (
                "Resolve the recorded review blocker before another decision."
            ),
            self.VERIFY_OUTPUT: "Verify the committed output before retrying.",
            self.RESUME_BATCH: "Resume the matching batch using the original inputs and options.",
            self.INSTALL_TOOL: "Install or select the required native tool.",
            self.EDIT_IN_APPLICATION: "Edit the named target in its authoring application.",
            self.EMBED_RESOURCE: "Embed the named rendering resource in the source document.",
        }[self]


@dataclass(frozen=True, slots=True)
class Remedy:
    """A producer-owned next action, independent of presentation wording."""

    action: RemedyAction
    target: str | None = None
    detail: str | None = None


DIAGNOSTIC_CHARACTERS = 4096


type FailureStatus = Literal[
    OutcomeKind.ERRORS, OutcomeKind.EXECUTION_FAILURE, OutcomeKind.USAGE_ERROR
]


@dataclass(frozen=True, slots=True)
class Failure:
    """The immutable public facts of an expected failure."""

    code: str
    message: str
    outcome_kind: FailureStatus
    remedy: Remedy | None = None
    problems: tuple[str, ...] = ()
    details: str = ""


@dataclass(frozen=True, slots=True)
class ReviewAssessmentIds:
    """Canonical identifier differences for an assessment of a bound review."""

    missing_questions: tuple[str, ...] = ()
    unknown_questions: tuple[str, ...] = ()
    rejected_questions: tuple[str, ...] = ()
    missing_advisories: tuple[str, ...] = ()
    unknown_advisories: tuple[str, ...] = ()
    disallowed_advisories: tuple[str, ...] = ()
    advisories_without_rationale: tuple[str, ...] = ()

    @property
    def brief(self) -> tuple[str, ...]:
        """List a few identifiers per category for human output."""
        categories = (
            ("Unanswered questions", self.missing_questions),
            ("Unknown question IDs", self.unknown_questions),
            ("Rejected questions", self.rejected_questions),
            ("Advisories without exceptions", self.missing_advisories),
            ("Unknown advisory IDs", self.unknown_advisories),
            ("Disallowed advisory IDs", self.disallowed_advisories),
            ("Advisories without rationale", self.advisories_without_rationale),
        )
        return tuple(_identifier_brief(label, ids) for label, ids in categories if ids)


_BRIEF_IDENTIFIERS = 3
_BRIEF_ID_LENGTH = 100


def _identifier_brief(label: str, ids: tuple[str, ...]) -> str:
    sample = ", ".join(
        repr(item[:_BRIEF_ID_LENGTH]) + ("…" if len(item) > _BRIEF_ID_LENGTH else "")
        for item in ids[:_BRIEF_IDENTIFIERS]
    )
    count = len(ids) - _BRIEF_IDENTIFIERS
    remaining = f" and {count} more" if count > 0 else ""
    return f"{label} include {sample}{remaining}."


@dataclass(frozen=True, slots=True)
class ReviewFieldProblem:
    """One invalid assessor field, described without disclosing its value."""

    field: Literal["reviewer", "reviewed_at", "rationale"]
    code: str
    message: str
    action: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewAssessmentFailure(Failure):
    """An invocation refused because its bound detached decision is incomplete or invalid."""

    assessment: ReviewAssessmentIds
    field_problems: tuple[ReviewFieldProblem, ...]
    action: str


class OdfA11yError(Exception):
    """An expected failure that every application boundary can report."""

    code: ClassVar[str] = "execution-failure"
    outcome_kind: ClassVar[FailureStatus] = OutcomeKind.EXECUTION_FAILURE
    default_remedy: ClassVar[Remedy | None] = None

    def __init__(
        self,
        message: str,
        *,
        remedy: Remedy | None = None,
        details: str = "",
        problems: tuple[str, ...] = (),
    ) -> None:
        self.message = message[:DIAGNOSTIC_CHARACTERS]
        self.problems = tuple(problem[:DIAGNOSTIC_CHARACTERS] for problem in problems)
        super().__init__(self.message + ("\n" + "\n".join(self.problems) if self.problems else ""))
        self.remedy = remedy if remedy is not None else self.default_remedy
        self.details = details[:DIAGNOSTIC_CHARACTERS]

    def as_record(self) -> Failure:
        return Failure(
            self.code, self.message, self.outcome_kind, self.remedy, self.problems, self.details
        )


class InvalidOption(OdfA11yError):
    """Options do not describe a supported invocation."""

    code = "invalid-option"
    outcome_kind = OutcomeKind.USAGE_ERROR


class PlanError(OdfA11yError):
    """The plan is malformed, unsupported or no longer bound to the source."""

    code = "invalid-plan"
    outcome_kind = OutcomeKind.USAGE_ERROR
    default_remedy = Remedy(RemedyAction.REGENERATE_PLAN)


class OutputOccupied(OdfA11yError):
    """The requested destination cannot be safely published."""

    code = "output-occupied"
    outcome_kind = OutcomeKind.USAGE_ERROR
    default_remedy = Remedy(RemedyAction.CHOOSE_OUTPUT)


class DocumentRefusal(OdfA11yError):
    """The source does not support the requested operation safely."""

    code = "document-refused"
    outcome_kind = OutcomeKind.ERRORS


class PackageError(DocumentRefusal):
    """An ODF container is unreadable, corrupt or unsafe."""

    code = "invalid-package"


class MissingMemberError(PackageError):
    """A required package member is absent."""

    code = "missing-member"


class XmlParseError(PackageError):
    """A required package member contains malformed XML."""

    code = "invalid-xml"


class ToolUnavailable(OdfA11yError):
    """A required native application cannot be found or identified."""

    code = "tool-unavailable"
    outcome_kind = OutcomeKind.EXECUTION_FAILURE
    default_remedy = Remedy(RemedyAction.INSTALL_TOOL)


class ToolFailure(OdfA11yError):
    """A native application failed, timed out or produced unusable output."""

    code = "tool-failed"
    outcome_kind = OutcomeKind.EXECUTION_FAILURE


class IoFailure(OdfA11yError):
    """An operating-system error occurred at a file-system boundary."""

    code = "io-failure"
    outcome_kind = OutcomeKind.EXECUTION_FAILURE

    @classmethod
    def from_oserror(cls, error: OSError) -> IoFailure:
        reason = error.strerror or str(error) or "operating-system error"
        return cls(f"{type(error).__name__}: {reason}")
