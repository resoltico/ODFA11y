# SPDX-License-Identifier: AGPL-3.0-only
"""Verify the independently required roles and detached publication decision."""

import hashlib
import json
from collections.abc import Callable, Set
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, get_args

from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator

from odfa11y.capture import capture_source
from odfa11y.contracts import Length, Pattern, decode
from odfa11y.errors import (
    Failure,
    PackageError,
    Remedy,
    ReviewAssessmentFailure,
    ReviewAssessmentIds,
    ReviewFieldProblem,
    ToolFailure,
)
from odfa11y.evidence.manifest import (
    CheckedManifest,
    DuplicateEvidenceKey,
    read_evidence_bytes,
    read_evidence_json,
)
from odfa11y.odf import OdfDocument, declared_version
from odfa11y.pdf.validation import (
    MAX_REPORT_BYTES,
    ValidationJob,
    parse_validation,
)
from odfa11y.plans import SOURCE_SHA256_PATTERN
from odfa11y.progress import Stage
from odfa11y.run import record as run_record
from odfa11y.run.ledger import (
    ArtifactRole,
    RemediatedStage,
    RunLedger,
    ValidatedStage,
)
from odfa11y.run.record import (
    RECORD_SCHEMA_VERSION,
    RUN_CONTRACT,
)
from odfa11y.run.review_plan import RunReview
from odfa11y.run.stage_policy import ledger_problem

MAX_EXTERNAL_REPORT_BYTES = 32 * 1024 * 1024
MAX_REVIEW_BYTES = 512 * 1024
REVIEW_POLICY = "production-2"
ReviewContract = Literal["artifact-review-2026-12-explicit-decision"]
REVIEW_CONTRACT = get_args(ReviewContract)[0]

type ReviewVerdict = Literal["approve", "reject"]


@dataclass(frozen=True, slots=True)
class ReviewEntryIds:
    """IDs declared by the author, including unanswered draft entries."""

    questions: Set[str]
    advisories: Set[str]


@dataclass(frozen=True, slots=True)
class DetachedProblem:
    """A rejected detached binding or assessment."""

    code: str
    message: str
    action: str | None = None
    assessment: ReviewAssessmentIds | None = None
    field_problems: tuple[ReviewFieldProblem, ...] = ()

    @property
    def details(self) -> tuple[str, ...]:
        """Provide concise human diagnostic detail for this problem."""
        secondary_fields = tuple(
            f"{item.message} {item.action}"
            for item in self.field_problems
            if item.code != self.code
        )
        return (*secondary_fields, *(self.assessment.brief if self.assessment else ()))


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    schema_version: Literal[2]
    manifest_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    artifact_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    policy: Literal["production-2"]
    reviewer: Annotated[str, Length(maximum=300)]
    reviewed_at: str
    decision: Literal["approve", "reject"]
    rationale: Annotated[str, Length(maximum=4096)]
    answers: dict[str, Literal["accept", "reject"]]
    exceptions: dict[str, Annotated[str, Length(maximum=4096)]]
    contract: ReviewContract


@cache
def _run_validator() -> Validator:
    resource = files("odfa11y").joinpath("schemas", "run.schema.json")
    return Draft202012Validator(json.loads(resource.read_text(encoding="utf-8")))


def read_run(
    root: Path, manifest: CheckedManifest, *, checkpoint: Callable[[], None] | None = None
) -> RunLedger:
    if "run.json" not in manifest.files:
        message = "The verified inventory lacks the required run.json record."
        raise PackageError(message)
    try:
        record, digest = read_evidence_json(
            root / "run.json", run_record.MAX_RUN_BYTES, checkpoint=checkpoint
        )
    except (OSError, ValueError, RecursionError, PackageError) as error:
        message = "Cannot read the run record as bounded, unambiguous UTF-8 JSON."
        raise PackageError(message) from error
    if digest != manifest.files["run.json"]:
        message = "The run record changed during verification."
        raise PackageError(message)
    if (
        not isinstance(record, dict)
        or type(record.get("schema_version")) is not int
        or record["schema_version"] != RECORD_SCHEMA_VERSION
        or record.get("contract") != RUN_CONTRACT
    ):
        message = (
            "Unsupported run record contract. Generate a fresh evidence bundle from the source "
            "and record a new detached review."
        )
        raise PackageError(message)
    try:
        valid = _run_validator().is_valid(record)
    except RecursionError:
        valid = False
    if not valid:
        message = "The run record does not satisfy its published schema."
        raise PackageError(message)
    return decode(RunLedger, record, label="run ledger", error=PackageError)


def check_run_artifacts(
    root: Path,
    run: RunLedger,
    manifest: CheckedManifest,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> list[str]:
    if checkpoint is not None:
        checkpoint()
    problem = (
        ledger_problem(run, set(manifest.files))
        or _candidate_schema_problem(root, run, manifest, checkpoint)
        or _validation_problem(root, run, manifest, checkpoint)
    )
    return [problem] if problem else []


def _candidate_schema_problem(
    root: Path, run: RunLedger, manifest: CheckedManifest, checkpoint: Callable[[], None] | None
) -> str | None:
    candidate = run.artifact(ArtifactRole.CANDIDATE)
    stage = run.stage(Stage.REMEDIATE).outcome
    if candidate is None or not isinstance(stage, RemediatedStage):
        return None
    schema = stage.observation.schema.candidate
    try:
        with capture_source(root / candidate, checkpoint=checkpoint) as captured:
            if captured.digest != manifest.files[candidate]:
                return "The retained ODF candidate changed during verification."
            version = declared_version(OdfDocument.open(captured.path))
    except OSError, PackageError:
        return "Cannot read the declared edition from the retained ODF candidate."
    if schema is None or schema.version != version:
        return "The candidate schema edition differs from the retained ODF declaration."
    return None


def _validation_problem(
    root: Path, run: RunLedger, manifest: CheckedManifest, checkpoint: Callable[[], None] | None
) -> str | None:
    binding = run.stage(Stage.VALIDATE_PDF).outcome
    if not isinstance(binding, ValidatedStage):
        return None
    candidate = run.artifact(ArtifactRole.CANDIDATE_PDF)
    retained = run.artifact(ArtifactRole.VALIDATOR_REPORT)
    if candidate is None or manifest.files.get(candidate) != binding.candidate_sha256:
        return "The validation stage names a different candidate PDF digest."
    if retained is None or manifest.files.get(retained) != binding.report_sha256:
        return "The validation stage names a different validator report digest."
    tool = run.toolchain.verapdf
    if tool is None or tool.name != "veraPDF":
        return "The validation stage lacks a matching tool identity."
    try:
        xml = read_evidence_bytes(root / retained, MAX_REPORT_BYTES, checkpoint=checkpoint)
        if hashlib.sha256(xml).hexdigest() != binding.report_sha256:
            return "The validator report changed during verification."
        result = parse_validation(
            xml,
            job=ValidationJob(Path(candidate), (root / candidate).stat().st_size),
            target=run.pdf_target,
            identity=tool,
            returncode=binding.returncode,
        )
    except (OSError, PackageError, ToolFailure) as error:
        message = error.message if isinstance(error, PackageError | ToolFailure) else "I/O failure."
        return f"Retained validator report is inconsistent or unreadable. {message}"
    actual = tuple(item.observation for item in result.failures)
    if binding.failures != actual:
        return "The validation stage lacks matching findings for the retained report."
    return None


class DetachedRecordProblem(PackageError):
    """A detached record has a specific contract, binding or assessment defect."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        action: str | None = None,
        remedy: Remedy | None = None,
        assessment: ReviewAssessmentIds | None = None,
        field_problems: tuple[ReviewFieldProblem, ...] = (),
    ) -> None:
        problem = DetachedProblem(code, message, action, assessment, field_problems)
        super().__init__(message, remedy=remedy, problems=problem.details)
        self.problem = replace(problem, message=self.message)

    def as_record(self) -> Failure:
        """Expose the specific problem at the public failure boundary."""
        return replace(super().as_record(), code=self.problem.code)


class ReviewAssessmentProblem(DetachedRecordProblem):
    """The decision binds to the evidence, but its assessment is invalid."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        action: str,
        assessment: ReviewAssessmentIds,
        field_problems: tuple[ReviewFieldProblem, ...],
        reviewer_declared: bool,
    ) -> None:
        self.assessment = assessment
        super().__init__(
            code, message, action=action, assessment=assessment, field_problems=field_problems
        )
        self.action = action
        self.reviewer_declared = reviewer_declared

    def as_record(self) -> ReviewAssessmentFailure:
        """Preserve exact assessment differences in the invocation failure."""
        return ReviewAssessmentFailure(
            self.problem.code,
            self.message,
            self.outcome_kind,
            problems=self.problems,
            assessment=self.assessment,
            field_problems=self.problem.field_problems,
            action=self.action,
        )


def read_review(path: Path, *, checkpoint: Callable[[], None] | None = None) -> object:
    try:
        value, _digest = read_evidence_json(path, MAX_REVIEW_BYTES, checkpoint=checkpoint)
    except DuplicateEvidenceKey as error:
        raise DetachedRecordProblem(
            "review-duplicate-key", "The detached review repeats a JSON key."
        ) from error
    except (OSError, ValueError, PackageError, RecursionError) as error:
        raise DetachedRecordProblem(
            "review-unreadable", "Cannot read bounded, unambiguous detached review JSON."
        ) from error
    return value


def evaluate_review(
    value: object,
    manifest: CheckedManifest,
    candidate: str | None,
    projection: RunReview,
    *,
    entries: ReviewEntryIds | None = None,
) -> ReviewVerdict:
    if not isinstance(value, dict) or value.get("contract") != REVIEW_CONTRACT:
        raise DetachedRecordProblem(
            "review-contract",
            "Unsupported detached review contract. Prepare a fresh review from verified evidence.",
        )
    try:
        record = decode(ReviewDecision, value, label="review", error=PackageError)
        declared = entries or ReviewEntryIds(record.answers.keys(), record.exceptions.keys())
        for text in (
            record.reviewer,
            record.rationale,
            record.reviewed_at,
            *record.exceptions.values(),
            *declared.questions,
            *declared.advisories,
        ):
            text.encode("utf-8")
    except (ValueError, PackageError, RecursionError) as error:
        raise DetachedRecordProblem(
            "review-malformed", "The detached review has invalid fields."
        ) from error
    if candidate is None:
        raise DetachedRecordProblem(
            "review-prerequisite", "A verified candidate PDF is required to bind a review."
        )
    if (
        record.manifest_sha256 != manifest.sha256
        or record.artifact_sha256 != manifest.files[candidate]
    ):
        raise DetachedRecordProblem(
            "review-binding", "The review does not bind to this manifest and candidate PDF."
        )
    _assess_review(record, projection, declared)
    return record.decision


def _decision_field_problems(record: ReviewDecision) -> tuple[ReviewFieldProblem, ...]:
    problems = []
    if not record.reviewer.strip():
        problems.append(
            ReviewFieldProblem(
                "reviewer",
                "review-reviewer-blank",
                "The bound review has no declared reviewer.",
                "Enter a nonblank reviewer name in the review.",
            )
        )
    if (timestamp_problem := _timestamp_problem(record.reviewed_at)) is not None:
        problems.append(timestamp_problem)
    if not record.rationale.strip():
        problems.append(
            ReviewFieldProblem(
                "rationale",
                "review-rationale-blank",
                "The bound review has a blank rationale.",
                "Explain the review decision in the rationale.",
            )
        )
    return tuple(problems)


def _timestamp_problem(value: str) -> ReviewFieldProblem | None:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return ReviewFieldProblem(
            "reviewed_at",
            "review-timestamp-invalid",
            "The bound review has a missing or invalid timestamp.",
            "Enter a valid UTC timestamp in the review.",
        )
    if timestamp.utcoffset() != timedelta(0):
        return ReviewFieldProblem(
            "reviewed_at",
            "review-timestamp-not-utc",
            "The bound review timestamp must be in UTC.",
            "Enter the review time in UTC with Z or +00:00.",
        )
    return None


def _assessment_ids(
    record: ReviewDecision, projection: RunReview, entries: ReviewEntryIds
) -> ReviewAssessmentIds:
    required = set(projection.question_ids)
    known_advisories = {item.id for item in projection.advisories}
    allowed = projection.admissible_advisories
    approving = record.decision == "approve"
    return ReviewAssessmentIds(
        missing_questions=tuple(sorted(required - record.answers.keys())) if approving else (),
        unknown_questions=tuple(sorted(entries.questions - required)),
        rejected_questions=tuple(
            sorted(key for key, answer in record.answers.items() if answer == "reject")
        )
        if approving
        else (),
        missing_advisories=tuple(sorted(allowed - record.exceptions.keys())) if approving else (),
        unknown_advisories=tuple(sorted(entries.advisories - known_advisories)),
        disallowed_advisories=tuple(sorted((entries.advisories & known_advisories) - allowed)),
        advisories_without_rationale=tuple(
            sorted(key for key, rationale in record.exceptions.items() if not rationale.strip())
        ),
    )


def _assess_review(record: ReviewDecision, projection: RunReview, entries: ReviewEntryIds) -> None:
    fields = _decision_field_problems(record)
    ids = _assessment_ids(record, projection, entries)
    if fields:
        first = fields[0]
        lead = (first.code, first.message, first.action)
    else:
        lead = _identifier_problem(ids)
    if lead is not None:
        code, message, action = lead
        raise ReviewAssessmentProblem(
            code,
            message,
            action=action,
            assessment=ids,
            field_problems=fields,
            reviewer_declared=all(problem.field != "reviewer" for problem in fields),
        )


def _identifier_problem(ids: ReviewAssessmentIds) -> tuple[str, str, str] | None:
    if ids.unknown_questions:
        return (
            "review-question-unknown",
            "The review names an unknown question ID.",
            "Check the current review questions and remove unknown IDs from the decision.",
        )
    if ids.rejected_questions:
        return (
            "review-contradiction",
            "The decision to approve contradicts a rejected review question.",
            "Resolve the rejected questions or record a decision to reject.",
        )
    if ids.unknown_advisories or ids.disallowed_advisories or ids.advisories_without_rationale:
        return (
            "review-exception-invalid",
            "A review exception needs an admissible warning occurrence and a rationale.",
            "Check the current advisories and record only admissible, reasoned exceptions.",
        )
    if ids.missing_questions:
        return (
            "review-question-unanswered",
            "Approve only after every required question is accepted.",
            "Assess and explicitly accept the unanswered questions before approval.",
        )
    if ids.missing_advisories:
        return (
            "review-exception-unanswered",
            "Every retained advisory warning requires an explicit exception.",
            "Assess the missing advisory occurrences and record their exceptions.",
        )
    return None


@dataclass(frozen=True, slots=True)
class ExternalValidatorAttachment:
    """An operator's declaration about a detached report for the exact PDF."""

    schema_version: Literal[1]
    manifest_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    artifact_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    report_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    tool: Annotated[str, Length(minimum=1, maximum=256)]
    scope: Annotated[str, Length(minimum=1, maximum=1024)]
    privacy: Annotated[str, Length(minimum=1, maximum=1024)]


def check_attachment(
    descriptor: Path,
    payload: Path,
    manifest: CheckedManifest,
    candidate: str | None,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> ExternalValidatorAttachment:
    """Bind the outside report as evidence of its receipt only."""
    if candidate is None:
        raise DetachedRecordProblem(
            "attachment-prerequisite", "A verified candidate PDF is required."
        )
    try:
        value, _digest = read_evidence_json(descriptor, MAX_REVIEW_BYTES, checkpoint=checkpoint)
    except DuplicateEvidenceKey as error:
        raise DetachedRecordProblem(
            "attachment-duplicate-key", "The external report declaration repeats a JSON key."
        ) from error
    except (OSError, ValueError, RecursionError, PackageError) as error:
        raise DetachedRecordProblem(
            "attachment-unreadable", "Cannot read the detached validator declaration."
        ) from error
    try:
        attachment = decode(
            ExternalValidatorAttachment, value, label="attachment", error=PackageError
        )
        for field in (attachment.tool, attachment.scope, attachment.privacy):
            field.encode("utf-8")
        with capture_source(
            payload, limit=MAX_EXTERNAL_REPORT_BYTES, checkpoint=checkpoint
        ) as captured:
            matches_report = captured.digest == attachment.report_sha256
    except (OSError, ValueError, RecursionError, PackageError) as error:
        raise DetachedRecordProblem(
            "attachment-invalid", "Cannot read the validator declaration or bounded report."
        ) from error
    if (
        not matches_report
        or attachment.manifest_sha256 != manifest.sha256
        or attachment.artifact_sha256 != manifest.files[candidate]
        or not all(text.strip() for text in (attachment.tool, attachment.scope, attachment.privacy))
    ):
        raise DetachedRecordProblem(
            "attachment-binding",
            "The external report declaration does not bind to these report and publication bytes.",
            action="Verify with the original report or prepare a matching attachment declaration.",
        )
    return attachment
