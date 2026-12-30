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
from odfa11y.run.review_plan import Advisory, RunReview, project_review
from odfa11y.run.verification import (
    REVIEW_POLICY,
    DetachedRecordProblem,
    Disposition,
    ExternalValidatorAttachment,
    ReviewAssessmentProblem,
    check_attachment,
    check_run_artifacts,
    evaluate_review,
    read_review,
    read_run,
)
from odfa11y.status import OutcomeKind

type CheckState = Literal["passed", "failed", "unmeasured"]


@dataclass(frozen=True, slots=True)
class DetachedProblem:
    """A rejected detached binding or assessment."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Independent integrity, stage completeness and human decision evidence."""

    schema_version: Literal[3] = field(default=3, init=False)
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
            disposition="blocked" if projection.readiness.state == "blocked" else "incomplete",
            reason=projection.readiness.reason,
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
    result = snapshot.result
    problems: list[DetachedProblem] = []
    if external_validator is not None:
        descriptor, payload = external_validator
        try:
            attached = check_attachment(
                descriptor,
                payload,
                snapshot.manifest,
                snapshot.run.artifact(ArtifactRole.CANDIDATE_PDF),
            )
        except DetachedRecordProblem as error:
            problems.append(DetachedProblem(error.problem_code, error.message))
            result = replace(result, attachment_binding="failed")
        else:
            result = replace(result, attachment_binding="passed", external_validator=attached)
    rejection = None
    if review is not None:
        try:
            decision, reason = evaluate_review(
                read_review(Path(review)),
                snapshot.manifest,
                snapshot.run.artifact(ArtifactRole.CANDIDATE_PDF),
                snapshot.review,
            )
        except DetachedRecordProblem as error:
            assessed = isinstance(error, ReviewAssessmentProblem)
            problems.append(DetachedProblem(error.problem_code, error.message))
            result = replace(
                result,
                review_binding="passed" if assessed else "failed",
                review_assessment="failed" if assessed else "unmeasured",
                reviewer_identity="declared" if assessed else "absent",
            )
        else:
            result = replace(
                result,
                review_binding="passed",
                review_assessment="passed",
                reviewer_identity="declared",
            )
            if decision == "blocked":
                rejection = reason
                result = replace(result, disposition="blocked", reason=reason)
            elif not problems and snapshot.review.readiness.state == "ready":
                result = replace(result, disposition="eligible", reason=reason)
    return replace(
        result,
        detached_problems=tuple(problems),
        problems=tuple(problem.message for problem in problems)
        + ((rejection,) if rejection else ()),
    )
