# SPDX-License-Identifier: AGPL-3.0-only
"""Load verified run evidence and independently assess requested detached records."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import PackageError, Remedy, RemedyAction
from odfa11y.evidence.manifest import CheckedManifest, inspect_bundle
from odfa11y.run.ledger import ArtifactRole, RunLedger
from odfa11y.run.questions import ReviewGroup
from odfa11y.run.record import ReviewQuestion
from odfa11y.run.review_plan import (
    Advisory,
    ReadinessReason,
    ReviewReadiness,
    RunReview,
    project_review,
)
from odfa11y.run.verification import (
    REVIEW_POLICY,
    DetachedProblem,
    DetachedRecordProblem,
    ExternalValidatorAttachment,
    ReviewAssessmentProblem,
    ReviewVerdict,
    check_attachment,
    check_run_artifacts,
    evaluate_review,
    read_review,
    read_run,
)
from odfa11y.status import OutcomeKind

type CheckState = Literal["passed", "failed", "unmeasured"]


type Disposition = Literal["eligible", "blocked", "incomplete"]
type SelectedReview = ReviewVerdict | DetachedRecordProblem | None
type SelectedAttachment = ExternalValidatorAttachment | DetachedRecordProblem | None


class DistributionReason(StrEnum):
    """Reasons determined by current verification and selected detached records."""

    EVIDENCE_INVALID = "evidence-invalid"
    REVIEW_REJECTED = "review-rejected"
    REVIEW_INVALID = "review-invalid"
    ATTACHMENT_INVALID = "attachment-invalid"
    APPROVED = "approved"

    @property
    def meaning(self) -> str:
        """Explain the cause of the current disposition."""
        return {
            self.EVIDENCE_INVALID: "Complete verified run evidence is required.",
            self.REVIEW_REJECTED: "The reviewer rejected distribution of the candidate.",
            self.REVIEW_INVALID: "The selected detached review failed verification.",
            self.ATTACHMENT_INVALID: "The selected validator attachment failed verification.",
            self.APPROVED: (
                "Production gates and the bound review approved distribution of the candidate."
            ),
        }[self]


@dataclass(frozen=True, slots=True)
class _Distribution:
    state: Disposition
    code: DistributionReason | ReadinessReason
    reason: str
    remedy: Remedy | None = None

    @classmethod
    def recorded(cls, state: Disposition, readiness: ReviewReadiness) -> _Distribution:
        return cls(state, readiness.code, readiness.reason, readiness.remedy)


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Independent integrity, stage completeness and human decision evidence."""

    schema_version: Literal[6] = field(default=6, init=False)
    problems: tuple[str, ...]
    integrity: CheckState
    run_format: CheckState = "unmeasured"
    completeness: CheckState = "unmeasured"
    review_binding: CheckState = "unmeasured"
    review_assessment: CheckState = "unmeasured"
    attachment_binding: CheckState = "unmeasured"
    detached_problems: tuple[DetachedProblem, ...] = ()
    reviewer_identity: Literal["absent", "declared"] = "absent"
    disposition: Disposition = "incomplete"
    reason_code: DistributionReason | ReadinessReason = DistributionReason.EVIDENCE_INVALID
    reason: str = DistributionReason.EVIDENCE_INVALID.meaning
    remedy: Remedy | None = field(default_factory=lambda: Remedy(RemedyAction.REGENERATE_EVIDENCE))
    recorded_readiness: ReviewReadiness | None = None
    manifest_sha256: str | None = None
    artifact_sha256: str | None = None
    review_policy: str | None = None
    questions: tuple[str, ...] = ()
    review_questions: tuple[ReviewQuestion, ...] = ()
    review_groups: tuple[ReviewGroup, ...] = ()
    advisories: tuple[Advisory, ...] = ()
    required_advisories: tuple[str, ...] = ()
    external_validator: ExternalValidatorAttachment | None = None

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Report whether requested verification or an explicit rejection failed the invocation."""
        return OutcomeKind.ERRORS if self.problems else OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the verification observations and disposition."""
        return record_dict(self)


@dataclass(frozen=True, slots=True)
class VerifiedEvidence:
    """Verified ledger and manifest used within one invocation."""

    manifest: CheckedManifest
    run: RunLedger
    result: VerificationResult
    review: RunReview


def inspect_evidence(
    root: Path, *, checkpoint: Callable[[], None] | None = None
) -> VerificationResult | VerifiedEvidence:
    """Load an intact evidence snapshot or report the failed inspection phase."""
    manifest, problems = inspect_bundle(root, checkpoint=checkpoint)
    if manifest is None or problems:
        return VerificationResult(tuple(problems), "failed")
    result = VerificationResult((), "passed", manifest_sha256=manifest.sha256)
    try:
        run = read_run(root, manifest, checkpoint=checkpoint)
    except PackageError as error:
        return replace(result, problems=(error.message,), run_format="failed")
    if problems := check_run_artifacts(root, run, manifest, checkpoint=checkpoint):
        return replace(result, problems=tuple(problems), run_format="passed", completeness="failed")
    if checkpoint is not None:
        checkpoint()
    projection = project_review(run, manifest.files.keys())
    candidate = run.artifact(ArtifactRole.CANDIDATE_PDF)
    return VerifiedEvidence(
        manifest,
        run,
        replace(
            result,
            run_format="passed",
            completeness="passed",
            artifact_sha256=manifest.files.get(candidate or ""),
            review_policy=REVIEW_POLICY,
            recorded_readiness=projection.readiness,
            questions=projection.question_ids,
            review_questions=projection.items,
            review_groups=projection.groups,
            advisories=projection.advisories,
            required_advisories=tuple(sorted(projection.admissible_advisories)),
        ),
        projection,
    )


@translate_io
def verify_evidence(
    directory: str | Path,
    *,
    review: str | Path | None = None,
    external_validator: tuple[Path, Path] | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> VerificationResult:
    """Check the bundle once, then evaluate each explicitly selected detached record."""
    snapshot = inspect_evidence(Path(directory), checkpoint=checkpoint)
    if isinstance(snapshot, VerificationResult):
        return snapshot
    candidate = snapshot.run.artifact(ArtifactRole.CANDIDATE_PDF)
    reviewed = _selected_review(review, snapshot, candidate, checkpoint)
    attached = _selected_attachment(external_validator, snapshot.manifest, candidate, checkpoint)
    decision = _distribution(snapshot.review.readiness, reviewed, attached)
    detached_problems = tuple(
        selected.problem
        for selected in (attached, reviewed)
        if isinstance(selected, DetachedRecordProblem)
    )
    review_binding, assessment, reviewer = _review_checks(reviewed)
    return replace(
        snapshot.result,
        review_binding=review_binding,
        review_assessment=assessment,
        reviewer_identity=reviewer,
        attachment_binding=_attachment_check(attached),
        external_validator=attached if isinstance(attached, ExternalValidatorAttachment) else None,
        detached_problems=detached_problems,
        problems=tuple(problem.message for problem in detached_problems)
        + ((DistributionReason.REVIEW_REJECTED.meaning,) if reviewed == "reject" else ()),
        disposition=decision.state,
        reason_code=decision.code,
        reason=decision.reason,
        remedy=decision.remedy,
    )


def _selected_review(
    review: str | Path | None,
    snapshot: VerifiedEvidence,
    candidate: str | None,
    checkpoint: Callable[[], None] | None,
) -> SelectedReview:
    if review is None:
        return None
    try:
        return evaluate_review(
            read_review(Path(review), checkpoint=checkpoint),
            snapshot.manifest,
            candidate,
            snapshot.review,
        )
    except DetachedRecordProblem as error:
        return error


def _selected_attachment(
    selected: tuple[Path, Path] | None,
    manifest: CheckedManifest,
    candidate: str | None,
    checkpoint: Callable[[], None] | None,
) -> SelectedAttachment:
    if selected is None:
        return None
    descriptor, payload = selected
    try:
        return check_attachment(descriptor, payload, manifest, candidate, checkpoint=checkpoint)
    except DetachedRecordProblem as error:
        return error


def _review_checks(
    reviewed: SelectedReview,
) -> tuple[CheckState, CheckState, Literal["absent", "declared"]]:
    if reviewed is None:
        return "unmeasured", "unmeasured", "absent"
    if isinstance(reviewed, ReviewAssessmentProblem):
        return "passed", "failed", "declared" if reviewed.reviewer_declared else "absent"
    if isinstance(reviewed, DetachedRecordProblem):
        return "failed", "unmeasured", "absent"
    return "passed", "passed", "declared"


def _attachment_check(attached: SelectedAttachment) -> CheckState:
    if attached is None:
        return "unmeasured"
    return "failed" if isinstance(attached, DetachedRecordProblem) else "passed"


def _distribution(
    readiness: ReviewReadiness,
    reviewed: SelectedReview,
    attached: SelectedAttachment,
) -> _Distribution:
    if readiness.state == "blocked":
        return _Distribution.recorded("blocked", readiness)
    if reviewed == "reject":
        return _Distribution(
            "blocked",
            DistributionReason.REVIEW_REJECTED,
            DistributionReason.REVIEW_REJECTED.meaning,
            Remedy(RemedyAction.RESOLVE_REJECTED_REVIEW),
        )
    if readiness.state == "incomplete":
        return _Distribution.recorded("incomplete", readiness)
    if isinstance(reviewed, DetachedRecordProblem):
        return _Distribution(
            "incomplete",
            DistributionReason.REVIEW_INVALID,
            reviewed.message,
            Remedy(RemedyAction.REPAIR_REVIEW, detail=reviewed.problem.action),
        )
    if isinstance(attached, DetachedRecordProblem):
        return _Distribution(
            "incomplete",
            DistributionReason.ATTACHMENT_INVALID,
            attached.message,
            Remedy(RemedyAction.REPAIR_ATTACHMENT, detail=attached.problem.action),
        )
    if reviewed == "approve":
        return _Distribution(
            "eligible",
            DistributionReason.APPROVED,
            DistributionReason.APPROVED.meaning,
        )
    return _Distribution.recorded("incomplete", readiness)
