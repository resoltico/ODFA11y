# SPDX-License-Identifier: AGPL-3.0-only
"""Publish only artifacts declared by completed run stages."""

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import cast

from odfa11y.audit.package import PackageMeasurements
from odfa11y.budget import Cancelled
from odfa11y.contracts import record_dict
from odfa11y.errors import IoFailure, OutputOccupied, PackageError
from odfa11y.evidence import (
    BinaryArtifact,
    BundleArtifact,
    HtmlArtifact,
    JsonArtifact,
    Redactor,
    XmlArtifact,
    write_bundle,
)
from odfa11y.evidence.bundle import BundleCommitInterrupted, EvidenceSizeExceeded
from odfa11y.evidence.failure import RecordedFailure
from odfa11y.native.tools import Toolchain
from odfa11y.odf import Detection
from odfa11y.pdf.validation import MAX_REPORT_BYTES, label_retained_job
from odfa11y.progress import Stage, Step, step
from odfa11y.publish import CommittedOutputFailure, PublicationInterruption, publish_bytes
from odfa11y.run import record as run_record
from odfa11y.run.ledger import (
    ArtifactEntry,
    ArtifactRole,
    DecisionObservation,
    FailedStage,
    FindingObservation,
    InapplicableStage,
    LedgerStage,
    ObservedStage,
    RemediatedStage,
    ReportObservation,
    RunLedger,
    SkippedStage,
    ValidatedStage,
)
from odfa11y.run.measurements import SealedMeasurement
from odfa11y.run.record import (
    CANDIDATE_PDF_NAME,
    VALIDATOR_REPORT_NAME,
    PrivateValidatorReportError,
    RunRecord,
    SealedRunInterruption,
    SealedRunSyncFailure,
    StageResult,
    ValidationEvidence,
)
from odfa11y.run.remediation import RemediationObservation
from odfa11y.run.review_plan import RunReview, project_review
from odfa11y.run.stage_policy import ledger_problem
from odfa11y.run.state import CandidateValidation, RunState
from odfa11y.status import CommitObservation, Crashed, NotApplicable, Refused, Skipped


def publish_evidence(
    state: RunState,
    target: Path,
    source: Detection,
    stages: tuple[StageResult, ...],
    render_review: Callable[[RunReview, Redactor], str],
) -> RunRecord:
    """Bind the retained validation report and publish the run-owned artifacts."""
    artifacts, inventory, expected_digests = _admitted_artifacts(state)
    redactor = Redactor.for_locations({
        "profile": state.work / "profile",
        "work": state.work,
        "capture": state.source.path.parent,
        "source": state.source.identity.path.parent,
        "output": target,
    })
    binding = None
    if validation := state.validation:
        artifact, binding = _retained_validation(validation, redactor)
        artifacts[VALIDATOR_REPORT_NAME] = artifact
        inventory.append(ArtifactEntry(ArtifactRole.VALIDATOR_REPORT, VALIDATOR_REPORT_NAME))
        expected_digests[VALIDATOR_REPORT_NAME] = binding.report_sha256
    ledger = _ledger(state, source, stages, tuple(inventory), binding)
    names = {*artifacts, "run.json", "REVIEW.html"}
    if problem := ledger_problem(ledger, names):
        raise PackageError(problem)
    review = project_review(ledger, names)
    record = RunRecord(
        document=ledger.document,
        source_name=ledger.source_name,
        source_sha256=ledger.source_sha256,
        fidelity_policy=ledger.fidelity_policy,
        profile=ledger.profile,
        stages=stages,
        toolchain=ledger.toolchain,
        fonts={"source": ledger.source_fonts, "remediated": ledger.candidate_fonts},
        plan=ledger.plan,
        decisions=state.plan.decisions,
        warning_policy=ledger.warning_policy,
        pdf_target=ledger.pdf_target,
        tool_timeout=ledger.tool_timeout,
        batch_binding=ledger.batch_binding,
        semantic_trace=ledger.semantic_trace,
        wall_time=ledger.wall_time,
        evidence_bytes=ledger.evidence_bytes,
        validation_evidence=binding,
        human_review=review.items,
        _provenance=state.provenance,
        _sealed_outcome=ledger.outcome_kind,
        _sealed_failed_stage=ledger.failed_stage,
    )
    artifacts["run.json"] = JsonArtifact(ledger.as_dict(), byte_limit=run_record.MAX_RUN_BYTES)
    artifacts["REVIEW.html"] = HtmlArtifact(lambda: render_review(review, redactor))
    sealed = False
    private_commit = (
        CommitObservation.UNPUBLISHED
        if state.private_validator_report is not None
        else CommitObservation.NOT_REQUESTED
    )
    try:
        with step(state.observer, Step.PUBLISH_EVIDENCE):
            write_bundle(
                target, artifacts, redactor, budget=state.budget, expected_digests=expected_digests
            )
            sealed = True
        if path := state.private_validator_report:
            state.budget.check_cancellation()
            private_commit = CommitObservation.UNKNOWN
            _publish_private_report(state, path, target, record)
            private_commit = CommitObservation.COMMITTED
            state.budget.check_cancellation()
    except CommittedOutputFailure as error:
        raise SealedRunSyncFailure(record, str(target), redactor.text(error.message)) from error
    except KeyboardInterrupt as interruption:
        if sealed or isinstance(interruption, BundleCommitInterrupted):
            if sealed and isinstance(interruption, PublicationInterruption):
                private_commit = CommitObservation.COMMITTED
            elif private_commit is CommitObservation.UNKNOWN and isinstance(
                interruption, Cancelled
            ):
                private_commit = CommitObservation.UNPUBLISHED
            raise SealedRunInterruption(
                record, str(target), requested_private_commit=private_commit
            ) from interruption
        raise
    return record


def _admitted_artifacts(
    state: RunState,
) -> tuple[dict[str, BundleArtifact], list[ArtifactEntry], dict[str, str]]:
    artifacts: dict[str, BundleArtifact] = {}
    inventory = [
        ArtifactEntry(ArtifactRole.LEDGER, "run.json"),
        ArtifactEntry(ArtifactRole.REVIEW_SHEET, "REVIEW.html"),
    ]
    expected_digests = {}
    if state.candidate_path is not None:
        artifacts[state.candidate_path.name] = BinaryArtifact(state.candidate_path)
        inventory.append(ArtifactEntry(ArtifactRole.CANDIDATE, state.candidate_path.name))
    for role, artifact in (
        (ArtifactRole.SOURCE_PDF, state.source_pdf),
        (ArtifactRole.CANDIDATE_PDF, state.candidate_pdf),
    ):
        if artifact is not None:
            artifacts[artifact.path.name] = BinaryArtifact(artifact.path)
            inventory.append(ArtifactEntry(role, artifact.path.name))
            expected_digests[artifact.path.name] = artifact.sha256
    if state.fidelity is not None:
        pages = {
            finding.details["diff_image"]: finding.details["page"]
            for finding in state.fidelity.report.findings
            if "diff_image" in finding.details
        }
        for image in state.fidelity.images:
            artifacts["diff/" + image.name] = BinaryArtifact(image)
            inventory.append(
                ArtifactEntry(
                    ArtifactRole.DIFF_IMAGE, "diff/" + image.name, cast(int, pages[image.name])
                )
            )
    return artifacts, inventory, expected_digests


def _retained_validation(
    validation: CandidateValidation, redactor: Redactor
) -> tuple[XmlArtifact, ValidationEvidence]:
    root = redactor.xml(validation.report.xml_root)
    label_retained_job(root, CANDIDATE_PDF_NAME)
    artifact = XmlArtifact.from_redacted(root)
    if len(artifact.data) > MAX_REPORT_BYTES:
        message = "The redacted veraPDF report exceeds its evidence size limit."
        raise EvidenceSizeExceeded(message)
    digest = hashlib.sha256(artifact.data).hexdigest()
    return artifact, ValidationEvidence(validation.pdf_sha256, digest, validation.report.returncode)


def _ledger(
    state: RunState,
    source: Detection,
    results: tuple[StageResult, ...],
    inventory: tuple[ArtifactEntry, ...],
    binding: ValidationEvidence | None,
) -> RunLedger:
    stages = []
    for stage in results:
        outcome = stage.outcome
        if stage.remediation is not None:
            observation = RemediationObservation.from_result(stage.remediation)
            failure = (
                RecordedFailure.observe(outcome.failure)
                if observation.accepted and isinstance(outcome, Refused | Crashed)
                else None
            )
            entry = RemediatedStage(observation, failure)
        elif isinstance(outcome, Refused | Crashed):
            entry = FailedStage(outcome.status, RecordedFailure.observe(outcome.failure))
        elif isinstance(outcome, Skipped):
            entry = SkippedStage(outcome.reason, outcome.stage)
        elif isinstance(outcome, NotApplicable):
            entry = InapplicableStage(outcome.reason)
        elif stage.name == Stage.VALIDATE_PDF and state.validation and binding:
            entry = ValidatedStage(
                binding.candidate_sha256,
                binding.report_sha256,
                binding.returncode,
                tuple(rule.observation for rule in state.validation.report.failures),
            )
        elif report := stage.report:
            entry = ObservedStage(
                ReportObservation(
                    report.kind,
                    tuple(
                        item.package_facts()
                        if isinstance(item, PackageMeasurements)
                        else cast(SealedMeasurement, item)
                        for item in report.facts
                    ),
                    tuple(
                        FindingObservation(
                            item.rule_id, item.message, item.location, dict(item.details)
                        )
                        for item in report.findings
                    ),
                    report.review_topics,
                )
            )
        else:
            entry = ObservedStage(None)
        stages.append(LedgerStage(stage.name, entry))
    return RunLedger(
        document=source,
        source_name=state.source.identity.name,
        source_sha256=state.source.digest,
        source_schema=(
            state.source_audit.schema.summary
            if state.source_audit is not None and state.source_audit.schema is not None
            else None
        ),
        fidelity_policy=state.plan.fidelity,
        plan=state.plan.header,
        decisions=tuple(
            DecisionObservation(decision.kind.id, decision.target, record_dict(decision.answer))
            for decision in state.plan.decisions
        ),
        profile=state.profile,
        warning_policy=state.warning_policy,
        pdf_target=state.pdf_target,
        toolchain=Toolchain(
            state.tools.libreoffice.identity if state.tools.libreoffice else None,
            state.tools.verapdf.identity if state.tools.verapdf else None,
        ),
        stages=tuple(stages),
        artifacts=inventory,
        source_fonts=state.source_fonts,
        candidate_fonts=state.candidate_fonts,
        semantic_trace=state.semantic_trace,
        batch_binding=state.batch_binding,
        tool_timeout=float(state.tools.timeout),
        wall_time=state.budget.wall_time,
        evidence_bytes=state.budget.evidence_bytes,
        odfa11y=state.provenance.odfa11y,
        python=state.provenance.python,
        platform=state.provenance.platform,
        environment=dict(state.provenance.locale.variables),
        libraries=dict(state.provenance.libraries),
        schemas=dict(state.provenance.schemas),
    )


def _publish_private_report(state: RunState, path: Path, target: Path, record: RunRecord) -> None:
    if state.validation is None:
        message = "The primary evidence is sealed. No raw validator report was produced."
        raise PrivateValidatorReportError(record, str(target), message, unavailable=True)
    try:
        publish_bytes(
            path,
            state.validation.report.raw_xml.encode("utf-8"),
            private=True,
            checkpoint=state.budget.checkpoint,
        )
    except CommittedOutputFailure as error:
        redactor = Redactor.for_locations({"output": target, "private-report": path})
        message = (
            "The primary evidence and private validator report were written. "
            + redactor.text(error.message)
        )
        raise PrivateValidatorReportError(record, str(target), message, committed=True) from error
    except (IoFailure, OutputOccupied) as error:
        message = (
            "The primary evidence is sealed. Private validator report publication failed. "
            "To capture a new private report, rerun with fresh output paths."
        )
        raise PrivateValidatorReportError(record, str(target), message) from error
