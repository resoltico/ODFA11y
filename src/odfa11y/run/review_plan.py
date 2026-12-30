# SPDX-License-Identifier: AGPL-3.0-only
"""Project sealed run facts into one review checklist and readiness assessment."""

from collections.abc import Set
from dataclasses import dataclass
from typing import Literal

from odfa11y.errors import Failure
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
from odfa11y.run.record import ReviewQuestion, Trace
from odfa11y.run.remediation import RemediationObservation
from odfa11y.status import OutcomeKind, Profile, WarningPolicy

type ReadinessState = Literal["ready", "blocked", "incomplete"]


@dataclass(frozen=True, slots=True)
class ReviewReadiness:
    """The recorded prerequisites for a detached review of a candidate."""

    state: ReadinessState
    reason: str
    action: str

    @property
    def label(self) -> str:
        return {
            "ready": "Ready for detached review when recorded",
            "blocked": "Distribution blocked when recorded",
            "incomplete": "Production evidence incomplete when recorded",
        }[self.state]


@dataclass(frozen=True, slots=True)
class Advisory:
    """A retained warning with a reference to its precise stage observation."""

    id: str
    artifact: str
    rule: str
    stage: Stage
    position: int


@dataclass(frozen=True, slots=True)
class ReviewFinding:
    id: str
    stage: Stage
    observation: FindingObservation


@dataclass(frozen=True, slots=True)
class ReviewStage:
    """Stage completion and gate are separate facts."""

    name: Stage
    completion: Literal["completed", "refused", "crashed", "skipped", "not-applicable"]
    gate: Literal["passed", "failed", "unmeasured"]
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
    for stage in run.stages:
        stages.append(_stage_row(stage, run.warning_policy))
        if isinstance(stage.outcome, RemediatedStage):
            remediation = stage.outcome.observation
        if not isinstance(stage.outcome, ObservedStage) or stage.outcome.report is None:
            continue
        for position, finding in enumerate(stage.outcome.report.findings, 1):
            reference = f"{stage.name}.{position}.{finding.rule_id}"
            if finding.severity in {Severity.ERROR, Severity.WARNING}:
                findings.append(ReviewFinding(reference, stage.name, finding))
            if finding.severity is Severity.WARNING and stage.name in roles:
                advisories.append(
                    Advisory(reference, roles[stage.name], finding.rule_id, stage.name, position)
                )
    return RunReview(
        run.source_name,
        run.profile,
        _readiness(run, has_pdf),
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


def _readiness(run: RunLedger, has_pdf: bool) -> ReviewReadiness:
    if failed := run.failed_stage:
        outcome = run.stage(failed).outcome
        reason = (
            f"{failed.label} did not complete."
            if isinstance(outcome, FailedStage)
            else f"{failed.label} did not pass its automated gate."
        )
        return ReviewReadiness(
            "blocked",
            reason,
            "Resolve the recorded blocker and run again into a fresh evidence directory.",
        )
    if run.profile != Profile.PRODUCTION or not has_pdf:
        return ReviewReadiness(
            "incomplete",
            "Distribution requires production evidence for the actual PDF.",
            "Run with the production profile into a fresh evidence directory.",
        )
    if any(
        not isinstance(stage.outcome, ObservedStage | RemediatedStage | ValidatedStage)
        for stage in run.stages
    ):
        return ReviewReadiness(
            "incomplete",
            "Distribution requires every production stage to pass.",
            "Complete the missing production stages in a fresh evidence directory.",
        )
    return ReviewReadiness(
        "ready",
        "A detached review of the exact candidate PDF is required.",
        "Use odfa11y evidence prepare-review to start the detached review.",
    )


def _stage_row(stage: LedgerStage, policy: WarningPolicy) -> ReviewStage:
    name = stage.name
    match stage.outcome:
        case FailedStage(kind=kind, failure=failure):
            detail = failure.message
            if name is Stage.VALIDATE_PDF:
                detail += " PDF/UA conformance was not established."
            return ReviewStage(name, kind, "unmeasured", detail, failure)
        case SkippedStage(reason=reason, dependency=dependency):
            detail = reason.meaning
            if dependency is not None:
                detail += f" Required stage is {dependency.label}."
            return ReviewStage(name, "skipped", "unmeasured", detail)
        case InapplicableStage(reason=reason):
            return ReviewStage(name, "not-applicable", "unmeasured", reason)
        case RemediatedStage(materialization_failure=failure) if failure is not None:
            return ReviewStage(name, "completed", "failed", failure.message, failure)
        case outcome:
            gate: Literal["passed", "failed", "unmeasured"] = (
                "failed" if stage.exit(policy) is not OutcomeKind.PASSED else "passed"
            )
            if name is Stage.AUDIT_SOURCE and gate == "passed":
                gate = "unmeasured"
            return ReviewStage(name, "completed", gate, _completion_detail(outcome, name))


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
