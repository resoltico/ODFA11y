# SPDX-License-Identifier: AGPL-3.0-only
"""Verify the independently required roles and detached publication decision."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, get_args

from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator

from odfa11y.capture import capture_source
from odfa11y.contracts import Length, Pattern, decode
from odfa11y.errors import PackageError, ToolFailure
from odfa11y.evidence.manifest import CheckedManifest, read_evidence_bytes, read_evidence_json
from odfa11y.odf import OdfDocument, declared_version
from odfa11y.pdf.validation import (
    MAX_REPORT_BYTES,
    ValidationJob,
    parse_validation,
)
from odfa11y.plans import SOURCE_SHA256_PATTERN
from odfa11y.progress import Stage
from odfa11y.rules.registry import Severity
from odfa11y.run import record as run_record
from odfa11y.run.ledger import (
    ArtifactRole,
    ObservedStage,
    RemediatedStage,
    RunLedger,
    ValidatedStage,
)
from odfa11y.run.questions import run_questions
from odfa11y.run.record import (
    RECORD_SCHEMA_VERSION,
    RUN_CONTRACT,
)
from odfa11y.run.stage_policy import ledger_problem
from odfa11y.status import Profile, WarningPolicy

MAX_EXTERNAL_REPORT_BYTES = 32 * 1024 * 1024
MAX_REVIEW_BYTES = 512 * 1024
REVIEW_POLICY = "production-1"
ReviewContract = Literal["artifact-review-2026-12-schema-diagnostics"]
REVIEW_CONTRACT = get_args(ReviewContract)[0]

type Disposition = Literal["eligible", "blocked", "incomplete"]
type ReviewReadiness = Literal["ready", "blocked", "incomplete"]


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    schema_version: Literal[1]
    manifest_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    artifact_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    policy: Literal["production-1"]
    reviewer: Annotated[str, Length(minimum=1, maximum=300)]
    reviewed_at: str
    decision: Literal["approve", "reject"]
    rationale: Annotated[str, Length(minimum=1, maximum=4096)]
    answers: dict[str, Literal["accept", "reject"]]
    exceptions: dict[str, Annotated[str, Length(minimum=1, maximum=4096)]]
    contract: ReviewContract


@cache
def _run_validator() -> Validator:
    resource = files("odfa11y").joinpath("schemas", "run.schema.json")
    return Draft202012Validator(json.loads(resource.read_text(encoding="utf-8")))


def read_run(root: Path, manifest: CheckedManifest) -> RunLedger:
    if "run.json" not in manifest.files:
        message = "The verified inventory lacks the required run.json record."
        raise PackageError(message)
    try:
        record, digest = read_evidence_json(root / "run.json", run_record.MAX_RUN_BYTES)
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


def check_run_artifacts(root: Path, run: RunLedger, manifest: CheckedManifest) -> list[str]:
    problem = (
        ledger_problem(run, set(manifest.files))
        or _candidate_schema_problem(root, run)
        or _validation_problem(root, run, manifest)
    )
    return [problem] if problem else []


def _candidate_schema_problem(root: Path, run: RunLedger) -> str | None:
    candidate = run.artifact(ArtifactRole.CANDIDATE)
    stage = run.stage(Stage.REMEDIATE).outcome
    if candidate is None or not isinstance(stage, RemediatedStage):
        return None
    schema = stage.observation.schema.candidate
    try:
        version = declared_version(OdfDocument.open(root / candidate))
    except OSError, PackageError:
        return "Cannot read the declared edition from the retained ODF candidate."
    if schema is None or schema.version != version:
        return "The candidate schema edition differs from the retained ODF declaration."
    return None


def _validation_problem(root: Path, run: RunLedger, manifest: CheckedManifest) -> str | None:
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
        xml = read_evidence_bytes(root / retained, MAX_REPORT_BYTES)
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


@dataclass(frozen=True, slots=True)
class Advisory:
    """One warning occurrence, bound to its serialized stage and artifact."""

    id: str
    artifact: str
    rule: str


def advisory_findings(run: RunLedger) -> tuple[Advisory, ...]:
    roles = {
        Stage.AUDIT_REMEDIATED: "candidate",
        Stage.AUDIT_PDF: "pdf",
        Stage.FIDELITY: "source-and-candidate-pdfs",
    }
    return tuple(
        Advisory(f"{stage}.{index}.{finding.rule_id}", role, finding.rule_id)
        for stage, role in roles.items()
        if (report := run.report(stage)) is not None
        for index, finding in enumerate(report.findings, 1)
        if finding.severity == Severity.WARNING
    )


def question_ids(run: RunLedger) -> tuple[str, ...]:
    questions, _ = run_questions(run)
    return tuple(sorted({item.id for item in questions}))


def review_readiness(run: RunLedger, manifest: CheckedManifest) -> tuple[ReviewReadiness, str]:
    if run.outcome_kind:
        return "blocked", "One or more automated gates failed."
    if run.profile != Profile.PRODUCTION or not run.artifact(ArtifactRole.CANDIDATE_PDF):
        return "incomplete", "Distribution requires production evidence for the actual PDF."
    if any(
        not isinstance(stage.outcome, ObservedStage | RemediatedStage | ValidatedStage)
        for stage in run.stages
    ):
        return "incomplete", "Distribution requires every production stage to pass."
    return "ready", "A detached review of the exact publication is required."


def evaluate_review(
    path: Path,
    manifest: CheckedManifest,
    run: RunLedger,
) -> tuple[Disposition, str]:
    try:
        value, _digest = read_evidence_json(path, MAX_REVIEW_BYTES)
    except (OSError, ValueError, PackageError, RecursionError) as error:
        message = "Cannot read the detached review in its supported format."
        raise PackageError(message) from error
    if not isinstance(value, dict) or value.get("contract") != REVIEW_CONTRACT:
        message = (
            "Unsupported detached review contract. Record a new detached review "
            "from the verified bundle's REVIEW.html and current review schema."
        )
        raise PackageError(message)
    try:
        record = decode(ReviewDecision, value, label="review", error=PackageError)
        timestamp = datetime.fromisoformat(record.reviewed_at)
    except (OSError, ValueError, PackageError, RecursionError) as error:
        message = "Cannot read the detached review in its supported format."
        raise PackageError(message) from error

    if (
        timestamp.utcoffset() != timedelta(0)
        or not record.reviewer.strip()
        or not record.rationale.strip()
    ):
        message = "The detached review requires a UTC timestamp, declared reviewer and rationale."
        raise PackageError(message)
    if (
        record.manifest_sha256 != manifest.sha256
        or record.artifact_sha256
        != manifest.files.get(run.artifact(ArtifactRole.CANDIDATE_PDF) or "")
        or set(record.answers) != set(question_ids(run))
    ):
        message = "The review does not bind to this manifest, PDF and complete question set."
        raise PackageError(message)
    allowed = (
        {item.id for item in advisory_findings(run)}
        if run.warning_policy == WarningPolicy.REVIEW
        else set()
    )
    if not record.exceptions.keys() <= allowed or any(
        not rationale.strip() for rationale in record.exceptions.values()
    ):
        message = "A review exception does not identify an admissible warning occurrence."
        raise PackageError(message)
    if record.decision == "approve" and record.exceptions.keys() != allowed:
        return "incomplete", "Every retained advisory warning requires an explicit exception."
    if record.decision == "approve" and "reject" in record.answers.values():
        message = "The decision to approve contradicts a rejected review question."
        raise PackageError(message)
    if record.decision == "reject":
        return "blocked", "The reviewer rejected the publication."
    return "eligible", "Production gates and the bound review approved the publication."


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
) -> ExternalValidatorAttachment:
    """Bind the outside report as evidence of its receipt only."""
    try:
        value, _digest = read_evidence_json(descriptor, MAX_REVIEW_BYTES)
        attachment = decode(
            ExternalValidatorAttachment, value, label="attachment", error=PackageError
        )
        with capture_source(payload, limit=MAX_EXTERNAL_REPORT_BYTES) as captured:
            matches_report = captured.digest == attachment.report_sha256
    except (OSError, ValueError, RecursionError, PackageError) as error:
        message = "Cannot read the detached validator attachment."
        raise PackageError(message) from error
    if (
        not matches_report
        or attachment.manifest_sha256 != manifest.sha256
        or attachment.artifact_sha256 != manifest.files.get(candidate or "")
        or not all(text.strip() for text in (attachment.tool, attachment.scope, attachment.privacy))
    ):
        message = (
            "The external report declaration does not bind to these report and publication bytes."
        )
        raise PackageError(message)
    return attachment
