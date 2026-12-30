# SPDX-License-Identifier: AGPL-3.0-only
"""Project sealed run facts into one review checklist and readiness assessment."""

from collections.abc import Set
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from odfa11y.contracts import JsonProperty
from odfa11y.errors import Failure, Remedy, RemedyAction
from odfa11y.progress import Stage
from odfa11y.rules.registry import Severity
from odfa11y.run.ledger import (
    ArtifactEntry,
    ArtifactRole,
    FailedStage,
    FindingObservation,
    InapplicableStage,
    LedgerStage,
    ObservedStage,
    RemediatedStage,
    RunLedger,
    SkippedStage,
    ValidatedStage,
)
from odfa11y.run.questions import ReviewGroup, run_questions
from odfa11y.run.record import FindingReference, ReviewQuestion, Trace
from odfa11y.run.remediation import RemediationObservation
from odfa11y.status import OutcomeKind, Profile, StageCompletion, StageGate, WarningPolicy

type ReadinessState = Literal["ready", "blocked", "incomplete"]


class ReadinessReason(StrEnum):
    STAGE_FAILED = "stage-failed"
    GATE_BLOCKED = "gate-blocked"
    PRODUCTION_REQUIRED = "production-required"
    PRODUCTION_INCOMPLETE = "production-incomplete"
    REVIEW_REQUIRED = "review-required"

    @property
    def meaning(self) -> str:
        return {
            self.STAGE_FAILED: "A required stage did not complete.",
            self.GATE_BLOCKED: "A completed stage did not pass its automated gate.",
            self.PRODUCTION_REQUIRED: (
                "Distribution requires production evidence for the actual PDF."
            ),
            self.PRODUCTION_INCOMPLETE: "Distribution requires every production stage to pass.",
            self.REVIEW_REQUIRED: "A detached review of the exact candidate PDF is required.",
        }[self]


@dataclass(frozen=True, slots=True)
class ChecklistWording:
    """Checklist labels that distinguish permitted actions from recorded references."""

    heading: str
    exception_count: str
    exception_row: str
    exception_link: str
    exception_instruction: str = ""


_REVIEW_CHECKLIST = ChecklistWording(
    "Human checklist",
    "Required warning exceptions",
    "Required warning exception",
    "Required exception at position {position}",
    "Explain the rationale for accepting this occurrence.",
)
_REFERENCE_CHECKLIST = ChecklistWording(
    "Checklist reference",
    "Warning occurrences for reference",
    "Warning occurrence for reference",
    "Warning reference at position {position}",
)


@dataclass(frozen=True, slots=True)
class ReviewReadiness:
    """The recorded prerequisites for a detached review of a candidate."""

    code: ReadinessReason
    stage: Stage | None = None

    def __post_init__(self) -> None:
        blocked = self.code in {ReadinessReason.STAGE_FAILED, ReadinessReason.GATE_BLOCKED}
        if (self.stage is not None) != blocked:
            message = "A blocked readiness assessment requires exactly one stage."
            raise ValueError(message)

    @JsonProperty
    def state(self) -> ReadinessState:
        match self.code:
            case ReadinessReason.STAGE_FAILED | ReadinessReason.GATE_BLOCKED:
                return "blocked"
            case ReadinessReason.PRODUCTION_REQUIRED | ReadinessReason.PRODUCTION_INCOMPLETE:
                return "incomplete"
            case ReadinessReason.REVIEW_REQUIRED:
                return "ready"

    @JsonProperty
    def reason(self) -> str:
        match self.code, self.stage:
            case ReadinessReason.STAGE_FAILED, Stage() as stage:
                return f"{stage.label} did not complete."
            case ReadinessReason.GATE_BLOCKED, Stage() as stage:
                return f"{stage.label} did not pass its automated gate."
            case _:
                return self.code.meaning

    @JsonProperty
    def remedy(self) -> Remedy:
        action = {
            ReadinessReason.STAGE_FAILED: RemedyAction.RESOLVE_RUN_BLOCKER,
            ReadinessReason.GATE_BLOCKED: RemedyAction.RESOLVE_RUN_BLOCKER,
            ReadinessReason.PRODUCTION_REQUIRED: RemedyAction.RUN_PRODUCTION,
            ReadinessReason.PRODUCTION_INCOMPLETE: RemedyAction.COMPLETE_PRODUCTION,
            ReadinessReason.REVIEW_REQUIRED: RemedyAction.PREPARE_REVIEW,
        }[self.code]
        return Remedy(action)

    @property
    def label(self) -> str:
        return {
            "ready": "Ready for detached review when recorded",
            "blocked": "Distribution blocked when recorded",
            "incomplete": "Production evidence incomplete when recorded",
        }[self.state]

    @property
    def checklist_note(self) -> str | None:
        return {
            "ready": None,
            "blocked": "Use these observations as a reference while resolving the blocker.",
            "incomplete": "Use these observations as a reference while completing the evidence.",
        }[self.state]

    @property
    def checklist(self) -> ChecklistWording:
        return _REVIEW_CHECKLIST if self.state == "ready" else _REFERENCE_CHECKLIST


@dataclass(frozen=True, slots=True)
class Advisory:
    """A retained warning with a reference to its precise stage observation."""

    id: str
    artifact: str
    rule: str
    stage: Stage
    position: int

    @property
    def finding(self) -> FindingReference:
        return FindingReference(self.stage, self.position, self.rule)


@dataclass(frozen=True, slots=True)
class ReviewFinding:
    reference: FindingReference
    observation: FindingObservation


@dataclass(frozen=True, slots=True)
class ReviewStage:
    """Stage completion and gate are separate facts."""

    name: Stage
    completion: StageCompletion
    gate: StageGate
    detail: str = ""
    failure: Failure | None = None

    @property
    def anchor(self) -> str:
        return f"stage-{self.name.value}"


@dataclass(frozen=True, slots=True)
class RunReview:
    """References and display rows drawn from the ledger and its admitted files."""

    source_name: str
    profile: Profile
    readiness: ReviewReadiness
    items: tuple[ReviewQuestion, ...]
    groups: tuple[ReviewGroup, ...]
    advisories: tuple[Advisory, ...]
    admissible_advisories: frozenset[str]
    stages: tuple[ReviewStage, ...]
    artifacts: tuple[ArtifactEntry, ...]
    findings: tuple[ReviewFinding, ...]
    semantic_trace: tuple[Trace, ...]
    remediation: RemediationObservation | None

    @property
    def question_ids(self) -> tuple[str, ...]:
        return tuple(sorted({item.id for item in self.items}))


def project_review(run: RunLedger, admitted: Set[str]) -> RunReview:
    """Use one derivation for evidence publication and independent verification."""
    artifacts = tuple(entry for entry in run.artifacts if entry.name in admitted)
    has_pdf = any(entry.role is ArtifactRole.CANDIDATE_PDF for entry in artifacts)
    items, groups = run_questions(run, has_pdf=has_pdf)
    findings = []
    advisories = []
    stages = []
    roles = {
        Stage.AUDIT_REMEDIATED: "candidate",
        Stage.AUDIT_PDF: "pdf",
        Stage.FIDELITY: "source-and-candidate-pdfs",
    }
    remediation = None
    blocker = None
    for stage in run.stages:
        outcome = stage.exit(run.warning_policy)
        row = _stage_row(stage, outcome)
        stages.append(row)
        if outcome is not OutcomeKind.PASSED and blocker is None:
            blocker = row
        if isinstance(stage.outcome, RemediatedStage):
            remediation = stage.outcome.observation
        if not isinstance(stage.outcome, ObservedStage) or stage.outcome.report is None:
            continue
        for position, finding in enumerate(stage.outcome.report.findings, 1):
            reference = FindingReference(stage.name, position, finding.rule_id)
            findings.append(ReviewFinding(reference, finding))
            if finding.severity is Severity.WARNING and stage.name in roles:
                advisories.append(
                    Advisory(reference.id, roles[stage.name], finding.rule_id, stage.name, position)
                )
    return RunReview(
        run.source_name,
        run.profile,
        _readiness(run.profile, has_pdf, stages, blocker),
        items,
        tuple(groups),
        tuple(advisories),
        frozenset(item.id for item in advisories)
        if run.warning_policy is WarningPolicy.REVIEW
        else frozenset(),
        tuple(stages),
        artifacts,
        tuple(findings),
        run.semantic_trace,
        remediation,
    )


def _readiness(
    profile: Profile, has_pdf: bool, stages: list[ReviewStage], blocker: ReviewStage | None
) -> ReviewReadiness:
    if blocker is not None:
        code = (
            ReadinessReason.STAGE_FAILED
            if blocker.completion is not StageCompletion.COMPLETED
            else ReadinessReason.GATE_BLOCKED
        )
        return ReviewReadiness(code, blocker.name)
    if profile != Profile.PRODUCTION or not has_pdf:
        return ReviewReadiness(ReadinessReason.PRODUCTION_REQUIRED)
    if any(stage.completion is not StageCompletion.COMPLETED for stage in stages):
        return ReviewReadiness(ReadinessReason.PRODUCTION_INCOMPLETE)
    return ReviewReadiness(ReadinessReason.REVIEW_REQUIRED)


def _stage_row(stage: LedgerStage, status: OutcomeKind) -> ReviewStage:
    name = stage.name
    match stage.outcome:
        case FailedStage(kind=kind, failure=failure):
            detail = failure.message
            if name is Stage.VALIDATE_PDF:
                detail += " PDF/UA conformance was not established."
            return ReviewStage(name, StageCompletion(kind), StageGate.UNMEASURED, detail, failure)
        case SkippedStage(reason=reason, dependency=dependency):
            detail = reason.meaning
            if dependency is not None:
                detail += f" Required stage is {dependency.label}."
            return ReviewStage(name, StageCompletion.SKIPPED, StageGate.UNMEASURED, detail)
        case InapplicableStage(reason=reason):
            return ReviewStage(name, StageCompletion.NOT_APPLICABLE, StageGate.UNMEASURED, reason)
        case RemediatedStage(materialization_failure=failure) if failure is not None:
            return ReviewStage(
                name,
                StageCompletion.failed(failure.outcome_kind),
                StageGate.UNMEASURED,
                failure.message,
                failure,
            )
        case outcome:
            completion = StageCompletion.COMPLETED
            gate = StageGate.for_stage(name, completion, blocked=status is not OutcomeKind.PASSED)
            return ReviewStage(name, completion, gate, _completion_detail(outcome, name))


def _completion_detail(
    outcome: ObservedStage | RemediatedStage | ValidatedStage, name: Stage
) -> str:
    match outcome:
        case ValidatedStage(returncode=0):
            return "veraPDF reported conformance."
        case ValidatedStage(failures=failures):
            return (
                f"veraPDF reported {len(failures)} failed rules. "
                "PDF/UA conformance was not established."
            )
        case RemediatedStage(observation=observation):
            return (
                f"Recorded {len(observation.edits)} edit outcomes. "
                f"Schema check {observation.schema.status}."
            )
        case ObservedStage(report=report):
            if report is None:
                return name.meaning
            return (
                f"Errors recorded: {report.error_count}. Warnings recorded: {report.warning_count}."
            )
