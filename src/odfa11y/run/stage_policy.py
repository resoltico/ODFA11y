# SPDX-License-Identifier: AGPL-3.0-only
"""Semantic consistency of the fixed ledger stage and artifact contract."""

from odfa11y.audit.schema import schema_diagnostics_problem
from odfa11y.decisions.edit import Status
from odfa11y.errors import PackageError
from odfa11y.families import REGISTRY
from odfa11y.families.spec import Unsupported
from odfa11y.odf.kinds import kind_for_media_type
from odfa11y.progress import Stage
from odfa11y.remediate.schema_assurance import SchemaTransition
from odfa11y.remediate.violations import ViolationKind
from odfa11y.rules.registry import PDF029, RULES
from odfa11y.run.ledger import (
    ArtifactRole,
    FailedStage,
    InapplicableStage,
    LedgerStage,
    ObservedStage,
    Outcome,
    RemediatedStage,
    RunLedger,
    SkippedStage,
    ValidatedStage,
    source_blocked,
)
from odfa11y.run.remediation import RemediationObservation
from odfa11y.run.stages import STAGES, Artifact, StageSpec
from odfa11y.status import OutcomeKind, Profile, SkipReason


def ledger_problem(run: RunLedger, names: set[str]) -> str | None:
    if run.plan.source.sha256 != run.source_sha256:
        return "The run source digest contradicts its reviewed plan."
    if run.document.kind is None or run.document.kind != kind_for_media_type(
        run.document.media_type
    ):
        return "The run document family contradicts the registered media type."
    if tuple(stage.name for stage in run.stages) != tuple(spec.name for spec in STAGES):
        return "Run stage inventory is incomplete or out of order."
    if problem := _inventory_problem(run, names):
        return problem
    if problem := _source_schema_problem(run):
        return problem
    available = set()
    for spec, entry in zip(STAGES, run.stages, strict=True):
        if problem := _stage_problem(run, spec, entry, available):
            return problem
        if spec.output and _supplies_artifact(entry):
            available.add(spec.output)
        if spec.role and (problem := _stage_artifacts_problem(run, spec.role, entry)):
            return problem
    return _trace_problem(run)


def _trace_problem(run: RunLedger) -> str | None:
    report = run.report(Stage.AUDIT_PDF)
    if report is None and run.semantic_trace:
        return "Semantic traces require a recorded PDF audit."
    mismatches = sum(item.state == "mismatch" for item in run.semantic_trace)
    findings = sum(item.rule_id == PDF029.id for item in report.findings) if report else 0
    if findings != mismatches:
        return "Semantic trace mismatches disagree with the blocking PDF audit findings."
    return None


def _source_schema_problem(run: RunLedger) -> str | None:
    schema = run.source_schema
    report = run.report(Stage.AUDIT_SOURCE)
    if schema is not None and report is None:
        return "The source schema observation lacks its source audit."
    if schema is None and report is not None and not source_blocked(report):
        return "The readable source audit lacks its schema observation."
    if schema is not None and schema.version != run.document.odf_version:
        return "The source schema edition differs from the recorded document edition."
    return schema_diagnostics_problem(
        schema, report.findings if report is not None else (), run.document.layout
    )


def _inventory_problem(run: RunLedger, actual_names: set[str]) -> str | None:
    names = [entry.name for entry in run.artifacts]
    reserved = {ArtifactRole.LEDGER: ["run.json"], ArtifactRole.REVIEW_SHEET: ["REVIEW.html"]}
    if len(set(names)) != len(names) or actual_names != set(names):
        return "The bundle inventory disagrees with its declared run artifact roles."
    for role, expected in reserved.items():
        if [entry.name for entry in run.artifacts if entry.role == role] != expected:
            return "The ledger and review sheet require their declared artifact roles."
    if any(
        (entry.role == ArtifactRole.DIFF_IMAGE) != (entry.index is not None)
        for entry in run.artifacts
    ):
        return "The artifact index contradicts its declared role."
    return None


def _stage_artifacts_problem(run: RunLedger, role: ArtifactRole, stage: LedgerStage) -> str | None:
    entries = [item for item in run.artifacts if item.role == role]
    outcome = stage.outcome
    if not _supplies_artifact(stage):
        return "An artifact contradicts its declared producer stage." if entries else None
    if role != ArtifactRole.DIFF_IMAGE:
        return (
            None if len(entries) == 1 else "The stage requires exactly one artifact for its role."
        )
    report = outcome.report if isinstance(outcome, ObservedStage) else None
    images = (
        {
            (f"diff/{name}", finding.details.get("page"))
            for finding in report.findings
            if (name := finding.details.get("diff_image"))
        }
        if report
        else set()
    )
    if images != {(item.name, item.index) for item in entries}:
        return "The fidelity images disagree with the recorded observations."
    return None


def _supplies_artifact(stage: LedgerStage) -> bool:
    outcome = stage.outcome
    if isinstance(outcome, RemediatedStage):
        return outcome.supplies_candidate
    if stage.name is Stage.AUDIT_SOURCE:
        return (
            isinstance(outcome, ObservedStage)
            and outcome.report is not None
            and not source_blocked(outcome.report)
        )
    return isinstance(outcome, ObservedStage | ValidatedStage)


def _stage_problem(
    run: RunLedger, spec: StageSpec, stage: LedgerStage, available: set[Artifact]
) -> str | None:
    outcome = stage.outcome
    if spec.minimum > run.profile:
        return (
            None
            if outcome == SkippedStage(SkipReason.PROFILE, None)
            else "A stage ran outside the recorded workflow profile."
        )
    if dependency := spec.missing_input(available.__contains__):
        return (
            None
            if outcome == SkippedStage(SkipReason.MISSING_INPUT, dependency)
            else "A stage lacks its declared prerequisite."
        )
    if isinstance(outcome, SkippedStage):
        return "An applicable stage was unexpectedly skipped."
    return _observation_problem(run, spec, outcome)


def _observation_problem(run: RunLedger, spec: StageSpec, outcome: Outcome) -> str | None:
    if isinstance(outcome, RemediatedStage):
        return _remediation_problem(run, spec, outcome)
    if isinstance(outcome, FailedStage) and (outcome.kind == "crashed") != (
        outcome.failure.outcome_kind is OutcomeKind.EXECUTION_FAILURE
    ):
        return "A stage failure conflicts with its recorded outcome."
    if isinstance(outcome, InapplicableStage):
        kind = run.document.kind
        if (
            run.profile is Profile.PRODUCTION
            or kind is None
            or spec.name not in {Stage.EXPORT_SOURCE, Stage.EXPORT_REMEDIATED}
            or not isinstance(REGISTRY[kind.family].export, Unsupported)
        ):
            return "The recorded stage cannot be inapplicable."
    if isinstance(outcome, ValidatedStage) and spec.name != Stage.VALIDATE_PDF:
        return "Validator observations were recorded by the wrong stage."
    if isinstance(outcome, ObservedStage):
        kind = outcome.report.kind if outcome.report else None
        if kind != spec.report or spec.name in {Stage.REMEDIATE, Stage.VALIDATE_PDF}:
            return "A stage recorded an unexpected report or observation."
        if outcome.report and any(
            finding.rule_id not in RULES for finding in outcome.report.findings
        ):
            return "A stage recorded an unregistered finding."
    return None


def _remediation_problem(run: RunLedger, spec: StageSpec, stage: RemediatedStage) -> str | None:
    if spec.name is not Stage.REMEDIATE:
        return "Remediation observations were recorded by the wrong stage."
    observation = stage.observation
    if not observation.accepted and stage.materialization_failure is not None:
        return "A guard-refused candidate cannot reach materialization."
    planned = {
        (decision.kind_id, decision.target.path if decision.target else None)
        for decision in run.decisions
    }
    if {(edit.kind_id, edit.decision_target) for edit in observation.edits} != planned:
        return "Recorded edit outcomes disagree with the input decisions."
    unanswered = {(item.kind_id, item.target) for item in observation.unanswered}
    if len(unanswered) != len(observation.unanswered) or planned & unanswered:
        return "The remediation record has invalid unanswered decisions."
    if observation.accepted and any(edit.status is Status.FAILED for edit in observation.edits):
        return "A failed edit cannot pass the remediation guard."
    if any(not edit.attempted and edit.status is not Status.FAILED for edit in observation.edits):
        return "An edit that did not run cannot establish a postcondition."
    return _remediation_schema_problem(run, observation)


def _remediation_schema_problem(run: RunLedger, observation: RemediationObservation) -> str | None:
    schema = observation.schema
    if run.source_schema is None:
        return "Remediation lacks a measured or unavailable source schema observation."
    if observation.accepted and schema.candidate is None:
        return "An accepted remediation lacks its candidate schema observation."
    try:
        SchemaTransition(run.source_schema, schema)
    except PackageError as error:
        return error.message
    if (schema.status == "failed") != (ViolationKind.SCHEMA_REGRESSION in observation.violations):
        return "Remediation schema regression disagrees with the recorded guard violations."
    report = run.report(Stage.AUDIT_REMEDIATED)
    if report is not None:
        return schema_diagnostics_problem(schema.candidate, report.findings, run.document.layout)
    return None
