# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit authoring of detached review and report binding records."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Annotated, Literal

from odfa11y.application.io_errors import OutputReceipt, publish_output, translate_io
from odfa11y.application.verify_evidence import (
    VerificationResult,
    VerifiedEvidence,
    inspect_evidence,
)
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, Length, Pattern, decode, record_dict
from odfa11y.errors import OutputOccupied, PackageError, Remedy, RemedyAction
from odfa11y.evidence.manifest import DuplicateEvidenceKey, read_evidence_json
from odfa11y.plans import SOURCE_SHA256_PATTERN
from odfa11y.publish import require_distinct, require_file_destination
from odfa11y.run.ledger import ArtifactRole
from odfa11y.run.record import QuestionArtifact
from odfa11y.run.review_plan import Advisory
from odfa11y.run.verification import (
    MAX_EXTERNAL_REPORT_BYTES,
    MAX_REVIEW_BYTES,
    REVIEW_CONTRACT,
    REVIEW_POLICY,
    DetachedRecordProblem,
    ExternalValidatorAttachment,
    ReviewContract,
    ReviewEntryIds,
    evaluate_review,
)

MAX_DRAFT_BYTES = 8 * 1024 * 1024
type Digest = Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]


@dataclass(frozen=True, slots=True)
class ReviewContext:
    """A stable reference into the evidence report and verified question inventory."""

    id: str
    artifact: QuestionArtifact


@dataclass(frozen=True, slots=True)
class ReviewDraft:
    """An explicitly unanswered draft for one exact production candidate."""

    schema_version: Literal[1]
    contract: Literal["odfa11y-review-draft/1"]
    final_contract: ReviewContract
    manifest_sha256: Digest
    artifact_sha256: Digest
    policy: Literal["production-2"]
    questions: tuple[ReviewContext, ...]
    advisories: tuple[Advisory, ...]
    reviewer: Annotated[str, Length(maximum=300)] | None = None
    reviewed_at: str | None = None
    decision: Literal["approve", "reject"] | None = None
    rationale: Annotated[str, Length(maximum=4096)] | None = None
    answers: dict[str, Literal["accept", "reject"] | None] = field(default_factory=dict)
    exceptions: dict[str, Annotated[str, Length(maximum=4096)] | None] = field(default_factory=dict)


def _require_snapshot(
    directory: Path, *, ready: bool, checkpoint: Callable[[], None] | None
) -> tuple[VerifiedEvidence, str]:
    snapshot = inspect_evidence(directory, checkpoint=checkpoint)
    if isinstance(snapshot, VerificationResult):
        raise DetachedRecordProblem(
            "evidence-invalid",
            "The evidence bundle failed verification.",
            remedy=Remedy(RemedyAction.REGENERATE_EVIDENCE),
        )
    readiness = snapshot.review.readiness
    if ready and readiness.state != "ready":
        raise DetachedRecordProblem("evidence-not-ready", readiness.reason, remedy=readiness.remedy)
    artifact = snapshot.result.artifact_sha256
    if artifact is None:
        raise DetachedRecordProblem(
            "candidate-required", "A verified candidate PDF is required.", remedy=readiness.remedy
        )
    return snapshot, artifact


def _destination(root: Path, destination: Path, *inputs: Path) -> None:
    if destination.resolve().is_relative_to(root.resolve()):
        message = "Choose a detached output outside the verified evidence bundle."
        raise OutputOccupied(message, remedy=Remedy(RemedyAction.CHOOSE_DISTINCT_FILE, root.name))
    for source in inputs:
        require_distinct(source, destination)
    require_file_destination(destination)


def _bound(record: JsonObject, limit: int, *, editable: bool = False) -> bytes:
    try:
        payload = (
            json.dumps(
                record,
                ensure_ascii=False,
                indent=2 if editable else None,
                separators=None if editable else (",", ":"),
                sort_keys=True,
            )
            + "\n"
        ).encode("utf-8")
    except UnicodeEncodeError as error:
        raise DetachedRecordProblem(
            "review-unicode", "Detached records require Unicode scalar text."
        ) from error
    if len(payload) > limit:
        raise DetachedRecordProblem(
            "review-size",
            "The detached record exceeds its reader limit. Generate smaller reviewed runs.",
        )
    return payload


def _blueprint(snapshot: VerifiedEvidence, artifact: str) -> ReviewDraft:
    result = snapshot.result
    allowed = snapshot.review.admissible_advisories
    advisories = tuple(item for item in result.advisories if item.id in allowed)
    return ReviewDraft(
        1,
        "odfa11y-review-draft/1",
        REVIEW_CONTRACT,
        snapshot.manifest.sha256,
        artifact,
        REVIEW_POLICY,
        tuple(ReviewContext(item.id, item.artifact) for item in result.review_questions),
        advisories,
        answers=dict.fromkeys(result.questions),
        exceptions={item.id: None for item in advisories},
    )


def _final(draft: ReviewDraft) -> JsonObject:
    return {
        "schema_version": 2,
        "contract": draft.final_contract,
        "policy": draft.policy,
        "manifest_sha256": draft.manifest_sha256,
        "artifact_sha256": draft.artifact_sha256,
        "reviewer": draft.reviewer or "",
        "reviewed_at": draft.reviewed_at or "",
        "decision": draft.decision,
        "rationale": draft.rationale or "",
        "answers": {key: value for key, value in draft.answers.items() if value is not None},
        "exceptions": {key: value for key, value in draft.exceptions.items() if value is not None},
    }


@translate_io
def prepare_review(
    directory: str | Path, destination: str | Path, *, checkpoint: Callable[[], None] | None = None
) -> OutputReceipt:
    """Write an unanswered draft after verifying the exact production bundle."""
    root, output = Path(directory), Path(destination)
    _destination(root, output)
    snapshot, artifact = _require_snapshot(root, ready=True, checkpoint=checkpoint)
    draft = _blueprint(snapshot, artifact)
    initial = _bound(record_dict(draft), MAX_DRAFT_BYTES, editable=True)
    minimum = replace(
        draft,
        reviewer="x",
        reviewed_at="20000101T00Z",
        decision="approve",
        rationale="x",
        answers=dict.fromkeys(draft.answers, "accept"),
        exceptions=dict.fromkeys(draft.exceptions, "x"),
    )
    _bound(record_dict(minimum), MAX_DRAFT_BYTES, editable=True)
    _bound(_final(minimum), MAX_REVIEW_BYTES)
    return publish_output(
        output,
        initial,
        "application/json",
        private=True,
        checkpoint=checkpoint,
        recheck=lambda: _destination(root, output),
    )


@translate_io
def finalize_review(
    directory: str | Path,
    draft: str | Path,
    destination: str | Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> OutputReceipt:
    """Validate an explicit decision against current evidence before writing it."""
    root, selected, output = Path(directory), Path(draft), Path(destination)
    _destination(root, output, selected)
    snapshot, _artifact = _require_snapshot(root, ready=True, checkpoint=checkpoint)
    try:
        value, _digest = read_evidence_json(selected, MAX_DRAFT_BYTES, checkpoint=checkpoint)
    except DuplicateEvidenceKey as error:
        raise DetachedRecordProblem(
            "draft-duplicate-key", "The review draft repeats a JSON key."
        ) from error
    except (OSError, ValueError, RecursionError, PackageError) as error:
        raise DetachedRecordProblem(
            "draft-unreadable", "Cannot read bounded, unambiguous draft JSON."
        ) from error
    if not isinstance(value, dict) or value.get("contract") != "odfa11y-review-draft/1":
        raise DetachedRecordProblem(
            "draft-contract", "Unsupported draft. Prepare a fresh review from verified evidence."
        )
    # Context is a reader aid. Validate decision IDs and bindings against the sealed facts.
    try:
        supplied = decode(ReviewDraft, value, label="review draft", error=PackageError)
    except PackageError as error:
        raise DetachedRecordProblem(
            "draft-malformed", "The review draft has invalid fields."
        ) from error
    if supplied.decision is None:
        raise DetachedRecordProblem(
            "review-unanswered",
            "Declare the review decision explicitly.",
        )
    final = _final(supplied)
    evaluate_review(
        final,
        snapshot.manifest,
        snapshot.run.artifact(ArtifactRole.CANDIDATE_PDF),
        snapshot.review,
        entries=ReviewEntryIds(supplied.answers.keys(), supplied.exceptions.keys()),
    )
    return publish_output(
        output,
        _bound(final, MAX_REVIEW_BYTES),
        "application/json",
        private=True,
        checkpoint=checkpoint,
        recheck=lambda: _destination(root, output, selected),
    )


@translate_io
def prepare_attachment(
    directory: str | Path,
    report: str | Path,
    destination: str | Path,
    *,
    tool: str,
    scope: str,
    privacy: str,
    checkpoint: Callable[[], None] | None = None,
) -> OutputReceipt:
    """Bind the receipt of a detached report without evaluating its content."""
    root, selected, output = Path(directory), Path(report), Path(destination)
    _destination(root, output, selected)
    snapshot, artifact = _require_snapshot(root, ready=False, checkpoint=checkpoint)
    if not all(text.strip() for text in (tool, scope, privacy)):
        raise DetachedRecordProblem(
            "attachment-description", "Declare the tool, scope and privacy statement."
        )
    with capture_source(
        selected, limit=MAX_EXTERNAL_REPORT_BYTES, checkpoint=checkpoint
    ) as captured:
        value = record_dict(
            ExternalValidatorAttachment(
                1, snapshot.manifest.sha256, artifact, captured.digest, tool, scope, privacy
            )
        )
    decode(ExternalValidatorAttachment, value, label="validator attachment", error=PackageError)
    return publish_output(
        output,
        _bound(value, MAX_REVIEW_BYTES),
        "application/json",
        private=True,
        checkpoint=checkpoint,
        recheck=lambda: _destination(root, output, selected),
    )
