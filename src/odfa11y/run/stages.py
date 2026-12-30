# SPDX-License-Identifier: AGPL-3.0-only
"""Fixed stage order and artifact dependencies, independent of acceptance gates."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from odfa11y.audit import plan_blockers
from odfa11y.audit.engine import inspect_document
from odfa11y.audit.export import acquire_export, native_export_settings
from odfa11y.audit.validation import validate_pdfua
from odfa11y.budget import BudgetExceeded
from odfa11y.errors import DocumentRefusal, IoFailure, OdfA11yError
from odfa11y.families.spec import PdfExport
from odfa11y.pdf.audit import inspect_pdf
from odfa11y.pdf.fidelity import compare_pdfs
from odfa11y.pdf.validation import PdfTarget, add_verapdf_findings
from odfa11y.progress import Stage, Step, StepState, step
from odfa11y.remediate import Candidate, execute_decisions
from odfa11y.remediate.execute import require_remediable
from odfa11y.report import Report, ReportKind
from odfa11y.rules import registry as rules
from odfa11y.run.ledger import ArtifactRole
from odfa11y.run.record import CANDIDATE_PDF_NAME, StageResult
from odfa11y.run.semantic_trace import observe_source, observe_trace
from odfa11y.run.state import CandidateValidation, RunState
from odfa11y.status import (
    Crashed,
    NotApplicable,
    OutcomeKind,
    Passed,
    Profile,
    Refused,
    Skipped,
    SkipReason,
    StageCompletion,
    StageOutcome,
    gate_outcome,
)


class Artifact(StrEnum):
    AUDITED_SOURCE = "audited_source"
    CANDIDATE = "candidate"
    SOURCE_PDF = "source_pdf"
    CANDIDATE_PDF = "candidate_pdf"

    @property
    def meaning(self) -> str:
        return {
            self.AUDITED_SOURCE: (
                "The source whose required parts the audit established as readable."
            ),
            self.CANDIDATE: "The guarded in-memory remediation candidate.",
            self.SOURCE_PDF: "The captured source's native PDF export.",
            self.CANDIDATE_PDF: "The guarded candidate's native PDF export.",
        }[self]


@dataclass(frozen=True, slots=True)
class StageSpec:
    name: Stage
    minimum: Profile
    inputs: tuple[Artifact, ...]
    run: Callable[[RunState], tuple[RunState, StageResult]]
    output: Artifact | None = None
    role: ArtifactRole | None = None
    report: ReportKind | None = None

    def missing_input(self, available: Callable[[Artifact], bool]) -> Stage | None:
        for artifact in self.inputs:
            if not available(artifact):
                return next(spec.name for spec in STAGES if spec.output is artifact)
        return None


def _audit_source(state: RunState) -> tuple[RunState, StageResult]:
    audit = inspect_document(state.document, subject=state.source.identity.name, schema=True)
    report = audit.report
    blocked = plan_blockers(report) is not None
    return replace(
        state,
        source_audit=audit,
        audited_source=None if blocked else state.document,
        source_semantics=observe_source(state.document)
        if not blocked and state.profile >= Profile.PDF
        else None,
    ), StageResult(
        Stage.AUDIT_SOURCE,
        gate_outcome(report, strict=state.warning_policy.strict) if blocked else Passed(report),
    )


def _remediate(state: RunState) -> tuple[RunState, StageResult]:
    document = _input(state.audited_source)
    require_remediable(document, state.source.identity.path)
    candidate = execute_decisions(
        document,
        state.source.identity.path,
        state.decisions,
        plan=state.plan,
        source_audit=_input(state.source_audit),
        checkpoint=state.budget.checkpoint,
    )
    if not isinstance(candidate, Candidate):
        message = "; ".join(item.message for item in candidate.result.violations)
        return state, StageResult(
            Stage.REMEDIATE, Refused(DocumentRefusal(message)), candidate.result
        )
    path = state.work / ("remediated" + state.source.path.suffix)
    try:
        candidate.materialize(path)
    except (OSError, OdfA11yError) as error:
        failure = IoFailure.from_oserror(error) if isinstance(error, OSError) else error
        outcome = (
            Crashed(failure)
            if failure.outcome_kind is OutcomeKind.EXECUTION_FAILURE
            else Refused(failure)
        )
        return state, StageResult(Stage.REMEDIATE, outcome, candidate.result)
    return replace(state, candidate=candidate, candidate_path=path), StageResult(
        Stage.REMEDIATE, Passed(), candidate.result
    )


def _audit_candidate(state: RunState) -> tuple[RunState, StageResult]:
    candidate = _input(state.candidate)
    # Guarded execution already audits this exact in-memory candidate.
    report = candidate.result.candidate
    report = _input(report)
    report.subject = "remediated" + state.source.path.suffix
    return replace(state, candidate_report=report), StageResult(
        Stage.AUDIT_REMEDIATED, gate_outcome(report, strict=state.warning_policy.strict)
    )


def _export(state: RunState, *, candidate: bool) -> tuple[RunState, StageResult]:
    name = Stage.EXPORT_REMEDIATED if candidate else Stage.EXPORT_SOURCE
    if not isinstance(state.family.export, PdfExport):
        reason = state.family.export.reason
        outcome: StageOutcome[Report] = (
            Refused(DocumentRefusal(reason))
            if state.profile is Profile.PRODUCTION
            else NotApplicable(reason)
        )
        return state, StageResult(name, outcome)
    document = (
        state.candidate.document if candidate and state.candidate else _input(state.audited_source)
    )
    office = state.tools.libreoffice
    office = _input(office)
    path = state.candidate_path if candidate else state.source.path
    path = _input(path)
    output = state.work / (CANDIDATE_PDF_NAME if candidate else "source.pdf")
    settings = native_export_settings(
        document,
        office,
        state.budget.call_timeout(state.tools.timeout),
        state.work / "profile",
        captured_identity=True,
    )
    admitted = acquire_export(
        state.operations.export,
        path,
        output,
        replace(settings, pdf2=state.pdf_target is PdfTarget.UA2),
        checkpoint=state.budget.check_time,
    )
    updated = (
        replace(state, candidate_pdf=admitted) if candidate else replace(state, source_pdf=admitted)
    )
    return updated, StageResult(name, Passed())


def _export_source(state: RunState) -> tuple[RunState, StageResult]:
    return _export(state, candidate=False)


def _export_candidate(state: RunState) -> tuple[RunState, StageResult]:
    return _export(state, candidate=True)


def _audit_pdf(state: RunState) -> tuple[RunState, StageResult]:
    candidate_pdf = _input(state.candidate_pdf)
    inspection = inspect_pdf(
        candidate_pdf.path, target=state.pdf_target, trace=True, checkpoint=state.budget.checkpoint
    )
    inspection.report.subject = "remediated.pdf"
    source_fonts = (
        inspect_pdf(
            state.source_pdf.path, target=state.pdf_target, checkpoint=state.budget.checkpoint
        ).fonts
        if state.source_pdf
        else None
    )
    trace = observe_trace(state, inspection.semantics)
    for observation in trace:
        if observation.state == "mismatch":
            inspection.report.raise_(rules.PDF029, observation.mismatch_message)
    return replace(
        state,
        pdf_report=inspection.report,
        semantic_trace=trace,
        source_fonts=source_fonts,
        candidate_fonts=inspection.fonts,
    ), StageResult(
        Stage.AUDIT_PDF, gate_outcome(inspection.report, strict=state.warning_policy.strict)
    )


def _validate(state: RunState) -> tuple[RunState, StageResult]:
    candidate_pdf = _input(state.candidate_pdf)
    validator = _input(state.tools.verapdf)
    candidate_pdf.require_unchanged()
    result = validate_pdfua(
        candidate_pdf.path,
        tool=validator,
        target=state.pdf_target,
        validator=state.operations.validate,
        timeout=state.budget.call_timeout(state.tools.timeout),
    )
    report = Report(kind=ReportKind.PDF_VALIDATION, subject=CANDIDATE_PDF_NAME)
    add_verapdf_findings(report, result)
    return replace(
        state, validation=CandidateValidation(result, candidate_pdf.sha256)
    ), StageResult(Stage.VALIDATE_PDF, gate_outcome(report, strict=state.warning_policy.strict))


def _fidelity(state: RunState) -> tuple[RunState, StageResult]:
    source_pdf = _input(state.source_pdf)
    candidate_pdf = _input(state.candidate_pdf)
    result = compare_pdfs(
        source_pdf.path,
        candidate_pdf.path,
        state.plan.fidelity,
        diff_dir=state.work / "diff",
        render=state.operations.render,
        checkpoint=state.budget.checkpoint,
    )
    report = result.report
    report.subject = "remediated.pdf vs source.pdf"
    return replace(state, fidelity=result), StageResult(
        Stage.FIDELITY, gate_outcome(report, strict=state.warning_policy.strict)
    )


STAGES = (
    StageSpec(
        Stage.AUDIT_SOURCE,
        Profile.SOURCE,
        (),
        _audit_source,
        Artifact.AUDITED_SOURCE,
        report=ReportKind.ODF,
    ),
    StageSpec(
        Stage.EXPORT_SOURCE,
        Profile.PDF,
        (Artifact.AUDITED_SOURCE,),
        _export_source,
        Artifact.SOURCE_PDF,
        ArtifactRole.SOURCE_PDF,
    ),
    StageSpec(
        Stage.REMEDIATE,
        Profile.SOURCE,
        (Artifact.AUDITED_SOURCE,),
        _remediate,
        Artifact.CANDIDATE,
        ArtifactRole.CANDIDATE,
    ),
    StageSpec(
        Stage.AUDIT_REMEDIATED,
        Profile.SOURCE,
        (Artifact.CANDIDATE,),
        _audit_candidate,
        report=ReportKind.ODF,
    ),
    StageSpec(
        Stage.EXPORT_REMEDIATED,
        Profile.PDF,
        (Artifact.CANDIDATE,),
        _export_candidate,
        Artifact.CANDIDATE_PDF,
        ArtifactRole.CANDIDATE_PDF,
    ),
    StageSpec(
        Stage.AUDIT_PDF, Profile.PDF, (Artifact.CANDIDATE_PDF,), _audit_pdf, report=ReportKind.PDF
    ),
    StageSpec(
        Stage.VALIDATE_PDF,
        Profile.PRODUCTION,
        (Artifact.CANDIDATE_PDF,),
        _validate,
        role=ArtifactRole.VALIDATOR_REPORT,
    ),
    StageSpec(
        Stage.FIDELITY,
        Profile.PDF,
        (Artifact.SOURCE_PDF, Artifact.CANDIDATE_PDF),
        _fidelity,
        role=ArtifactRole.DIFF_IMAGE,
        report=ReportKind.FIDELITY,
    ),
)


def run_stage(spec: StageSpec, state: RunState) -> tuple[RunState, StageResult]:
    state.budget.check_time()
    with step(state.observer, Step(spec.name)) as progress:
        if state.profile < spec.minimum:
            progress.state = StepState.SKIPPED
            return state, StageResult(spec.name, Skipped(SkipReason.PROFILE))
        if producer := spec.missing_input(
            lambda artifact: getattr(state, artifact.value) is not None
        ):
            progress.state = StepState.SKIPPED
            return state, StageResult(spec.name, Skipped(SkipReason.MISSING_INPUT, producer))
        try:
            updated, result = spec.run(state)
        except BudgetExceeded:
            raise
        except OSError as error:
            result = StageResult(spec.name, Crashed(IoFailure.from_oserror(error)))
            updated = state
        except OdfA11yError as error:
            result = StageResult(
                spec.name,
                Crashed(error)
                if error.outcome_kind is OutcomeKind.EXECUTION_FAILURE
                else Refused(error),
            )
            updated = state
        match result.completion:
            case StageCompletion.REFUSED | StageCompletion.CRASHED:
                progress.state = StepState.FAILED
            case StageCompletion.SKIPPED | StageCompletion.NOT_APPLICABLE:
                progress.state = StepState.SKIPPED
        return updated, result


def _input[T](value: T | None) -> T:
    if value is None:
        message = "Stage invoked without its declared input"
        raise ValueError(message)
    return value
