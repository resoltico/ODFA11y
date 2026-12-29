# SPDX-License-Identifier: AGPL-3.0-only
"""Verify a run's evidence and optionally evaluate a detached review."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import PackageError
from odfa11y.evidence.manifest import inspect_bundle
from odfa11y.run.ledger import ArtifactRole
from odfa11y.run.verification import (
    REVIEW_POLICY,
    Advisory,
    Disposition,
    ExternalValidatorAttachment,
    advisory_findings,
    check_attachment,
    check_run_artifacts,
    evaluate_review,
    question_ids,
    read_run,
    review_readiness,
)
from odfa11y.status import OutcomeKind

type CheckState = Literal["passed", "failed", "unmeasured"]


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """Independent integrity, stage completeness and human decision evidence."""

    schema_version: Literal[2] = field(default=2, init=False)
    problems: tuple[str, ...]
    integrity: CheckState
    run_format: CheckState = "unmeasured"
    completeness: CheckState = "unmeasured"
    review_binding: CheckState = "unmeasured"
    reviewer_identity: Literal["absent", "declared"] = "absent"
    disposition: Disposition = "incomplete"
    reason: str = "Complete verified run evidence is required."
    manifest_sha256: str | None = None
    artifact_sha256: str | None = None
    review_policy: str | None = None
    questions: tuple[str, ...] = ()
    advisories: tuple[Advisory, ...] = ()
    external_validator: ExternalValidatorAttachment | None = None

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Verification failures and complete rejection exit with findings."""
        return OutcomeKind.ERRORS if self.problems else OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the use case's result contract."""
        return record_dict(self)


@translate_io
def verify_evidence(
    directory: str | Path,
    *,
    review: str | Path | None = None,
    external_validator: tuple[Path, Path] | None = None,
) -> VerificationResult:
    """Check bundle integrity and evidence roles, then evaluate the selected review."""
    root = Path(directory)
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
    readiness, reason = review_readiness(run, manifest)
    candidate = run.artifact(ArtifactRole.CANDIDATE_PDF)
    result = replace(
        result,
        run_format="passed",
        completeness="passed",
        disposition="incomplete" if readiness == "ready" else readiness,
        reason=reason,
        artifact_sha256=manifest.files.get(candidate or ""),
        review_policy=REVIEW_POLICY,
        questions=question_ids(run),
        advisories=advisory_findings(run),
    )
    if external_validator is not None:
        descriptor, payload = external_validator
        try:
            attached = check_attachment(descriptor, payload, manifest, candidate)
        except PackageError as error:
            return replace(result, problems=(error.message,))
        result = replace(result, external_validator=attached)
    if review is None:
        return result
    try:
        decision, review_reason = evaluate_review(Path(review), manifest, run)
    except PackageError as error:
        return replace(result, problems=(error.message,), review_binding="failed")
    if readiness != "ready":
        return replace(result, review_binding="passed", reviewer_identity="declared")
    return replace(
        result,
        review_binding="passed",
        reviewer_identity="declared",
        disposition=decision,
        reason=review_reason,
        problems=(review_reason,) if decision == "blocked" else (),
    )
