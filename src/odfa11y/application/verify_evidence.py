# SPDX-License-Identifier: AGPL-3.0-only
"""Load verified run evidence and independently assess requested detached records."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import PackageError
from odfa11y.evidence.manifest import CheckedManifest, inspect_bundle
from odfa11y.run.ledger import ArtifactRole, RunLedger
from odfa11y.run.questions import ReviewGroup
from odfa11y.run.record import ReviewQuestion
from odfa11y.run.review_plan import Advisory, ReviewReadiness, RunReview, project_review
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

REJECTED = "The reviewer rejected distribution of the candidate."


@dataclass(frozen=True, slots=True)
class _Distribution:
    state: Disposition
    reason: str
    action: str | None = None


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Independent integrity, stage completeness and human decision evidence."""

    schema_version: Literal[5] = field(default=5, init=False)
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
    reason: str = "Complete verified run evidence is required."
    action: str | None = None
    manifest_sha256: str | None = None
    artifact_sha256: str | None = None
    review_policy: str | None = None
    questions: tuple[str, ...] = ()
    review_questions: tuple[ReviewQuestion, ...] = ()
    review_groups: tuple[ReviewGroup, ...] = ()
    advisories: tuple[Advisory, ...] = ()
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


def inspect_evidence(root: Path) -> VerificationResult | VerifiedEvidence:
    """Load an intact evidence snapshot or report the failed inspection phase."""
    manifest, problems = inspect_bundle(root)
    if manifest is None or problems:
        return VerificationResult(tuple(problems), "failed")
    result = VerificationResult((), "passed", manifest_sha256=manifest.sha256)
    try:
        run = read_run(root, manifest)
    except PackageError as error:
        return replace(result, problems=(error.message,), run_format="failed")
    if problems := check_run_artifacts(root, run, manifest):
        return replace(result, problems=tuple(problems), run_format="passed", completeness="failed")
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
            questions=projection.question_ids,
            review_questions=projection.items,
            review_groups=projection.groups,
            advisories=projection.advisories,
        ),
        projection,
    )


@translate_io
def verify_evidence(
    directory: str | Path,
    *,
    review: str | Path | None = None,
    external_validator: tuple[Path, Path] | None = None,
) -> VerificationResult:
    """Check the bundle once, then evaluate each explicitly selected detached record."""
    snapshot = inspect_evidence(Path(directory))
    if isinstance(snapshot, VerificationResult):
        return snapshot
    candidate = snapshot.run.artifact(ArtifactRole.CANDIDATE_PDF)
    reviewed = _selected_review(review, snapshot, candidate)
    attached = _selected_attachment(external_validator, snapshot.manifest, candidate)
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
        + ((REJECTED,) if reviewed == "reject" else ()),
        disposition=decision.state,
        reason=decision.reason,
        action=decision.action,
    )


def _selected_review(
    review: str | Path | None, snapshot: VerifiedEvidence, candidate: str | None
) -> SelectedReview:
    if review is None:
        return None
    try:
        return evaluate_review(
            read_review(Path(review)), snapshot.manifest, candidate, snapshot.review
        )
    except DetachedRecordProblem as error:
        return error


def _selected_attachment(
    selected: tuple[Path, Path] | None, manifest: CheckedManifest, candidate: str | None
) -> SelectedAttachment:
    if selected is None:
        return None
    descriptor, payload = selected
    try:
        return check_attachment(descriptor, payload, manifest, candidate)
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
        return _Distribution("blocked", readiness.reason, readiness.action)
    if reviewed == "reject":
        return _Distribution(
            "blocked", REJECTED, "Resolve the recorded review blocker before another decision."
        )
    if readiness.state == "incomplete":
        return _Distribution("incomplete", readiness.reason, readiness.action)
    if isinstance(reviewed, DetachedRecordProblem):
        return _Distribution(
            "incomplete",
            reviewed.message,
            reviewed.problem.action or "Prepare and finalize a review for the verified bundle.",
        )
    if isinstance(attached, DetachedRecordProblem):
        return _Distribution(
            "incomplete",
            attached.message,
            attached.problem.action or "Check the attachment declaration and report. Verify again.",
        )
    if reviewed == "approve":
        return _Distribution(
            "eligible",
            "Production gates and the bound review approved distribution of the candidate.",
        )
    return _Distribution("incomplete", readiness.reason, readiness.action)
