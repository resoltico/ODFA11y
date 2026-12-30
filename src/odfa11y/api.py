# SPDX-License-Identifier: AGPL-3.0-only
"""ODFA11y's application API: explicit decisions, guarded workflows and typed results."""

from odfa11y.application.audit import AuditCheck, AuditInput, AuditResult, audit
from odfa11y.application.batch import BatchPreview, BulkPlan, batch, bulk_plan, preview_batch
from odfa11y.application.compare import ComparisonResult, compare
from odfa11y.application.detached import finalize_review, prepare_attachment, prepare_review
from odfa11y.application.doctor import DoctorResult, doctor
from odfa11y.application.export import ExportResult, export
from odfa11y.application.io_errors import FileTarget, OutputReceipt, copy_example
from odfa11y.application.native import NativeTools
from odfa11y.application.plan import (
    FormattedPlan,
    PlanCheck,
    PlanDiff,
    PlanResult,
    check_plan,
    diff_plans,
    format_plan,
    plan,
)
from odfa11y.application.remediate import preview_remediation, publish_remediation
from odfa11y.application.report_output import ArtifactRepresentation, SarifRequest
from odfa11y.application.run import run
from odfa11y.application.settings import (
    WORKFLOW_OPTIONS,
    SettingApplicability,
    SettingReason,
    SettingState,
    WorkflowOption,
    WorkflowSettingRefusal,
    WorkflowSettings,
    workflow_settings,
)
from odfa11y.application.tools import Tools
from odfa11y.application.verify_evidence import (
    DistributionReason,
    VerificationResult,
    verify_evidence,
)
from odfa11y.batch import BatchRecord, BatchSummary
from odfa11y.batch.record import BATCH_RESULT_VERSION
from odfa11y.budget import Cancelled, CancelRequest
from odfa11y.decisions import Decision, DecisionKind, DecisionScope, OpenDecision, decode_answer
from odfa11y.errors import (
    DocumentRefusal,
    Failure,
    InvalidOption,
    IoFailure,
    OdfA11yError,
    OutputOccupied,
    PlanError,
    Remedy,
    RemedyAction,
    ReviewAssessmentFailure,
    ReviewAssessmentIds,
    ToolFailure,
    ToolUnavailable,
)
from odfa11y.pdf.validation import PdfTarget
from odfa11y.plans import Plan, PlanHeader, SourceBinding
from odfa11y.progress import ProgressEvent, ProgressObserver, Stage, Step, StepState
from odfa11y.remediate import RemediationResult
from odfa11y.remediate.catalogue import load_plan, registered_kinds
from odfa11y.remediate.result import PublicationState
from odfa11y.report import Location, Report
from odfa11y.report.command import InvocationFailure, invocation_failure
from odfa11y.rules.coverage import coverage_map, explain_rule
from odfa11y.run.record import (
    FindingReference,
    PrivateValidatorReportError,
    QuestionArtifact,
    ReviewQuestion,
    RunInterrupted,
    RunOutputFailure,
    RunRecord,
    SealedRunCleanupFailure,
    SealedRunInterruption,
    SealedRunOutputError,
    SealedRunSyncFailure,
    StageResult,
    TraceReference,
)
from odfa11y.run.review_plan import ReadinessReason, ReviewReadiness, ReviewStage
from odfa11y.status import (
    CommitObservation,
    Crashed,
    GateFailed,
    NotApplicable,
    OutcomeKind,
    Passed,
    Profile,
    Refused,
    Skipped,
    StageCompletion,
    StageGate,
    WarningPolicy,
)
from odfa11y.targets import Fingerprint, Target, TargetPath
from odfa11y.version import __version__

__all__ = [
    "BATCH_RESULT_VERSION",
    "WORKFLOW_OPTIONS",
    "ArtifactRepresentation",
    "AuditCheck",
    "AuditInput",
    "AuditResult",
    "BatchPreview",
    "BatchRecord",
    "BatchSummary",
    "BulkPlan",
    "CancelRequest",
    "Cancelled",
    "CommitObservation",
    "ComparisonResult",
    "Crashed",
    "Decision",
    "DecisionKind",
    "DecisionScope",
    "DistributionReason",
    "DoctorResult",
    "DocumentRefusal",
    "ExportResult",
    "Failure",
    "FileTarget",
    "FindingReference",
    "Fingerprint",
    "FormattedPlan",
    "GateFailed",
    "InvalidOption",
    "InvocationFailure",
    "IoFailure",
    "Location",
    "NativeTools",
    "NotApplicable",
    "OdfA11yError",
    "OpenDecision",
    "OutcomeKind",
    "OutputOccupied",
    "OutputReceipt",
    "Passed",
    "PdfTarget",
    "Plan",
    "PlanCheck",
    "PlanDiff",
    "PlanError",
    "PlanHeader",
    "PlanResult",
    "PrivateValidatorReportError",
    "Profile",
    "ProgressEvent",
    "ProgressObserver",
    "PublicationState",
    "QuestionArtifact",
    "ReadinessReason",
    "Refused",
    "RemediationResult",
    "Remedy",
    "RemedyAction",
    "Report",
    "ReviewAssessmentFailure",
    "ReviewAssessmentIds",
    "ReviewQuestion",
    "ReviewReadiness",
    "ReviewStage",
    "RunInterrupted",
    "RunOutputFailure",
    "RunRecord",
    "SarifRequest",
    "SealedRunCleanupFailure",
    "SealedRunInterruption",
    "SealedRunOutputError",
    "SealedRunSyncFailure",
    "SettingApplicability",
    "SettingReason",
    "SettingState",
    "Skipped",
    "SourceBinding",
    "Stage",
    "StageCompletion",
    "StageGate",
    "StageResult",
    "Step",
    "StepState",
    "Target",
    "TargetPath",
    "ToolFailure",
    "ToolUnavailable",
    "Tools",
    "TraceReference",
    "VerificationResult",
    "WarningPolicy",
    "WorkflowOption",
    "WorkflowSettingRefusal",
    "WorkflowSettings",
    "__version__",
    "audit",
    "batch",
    "bulk_plan",
    "check_plan",
    "compare",
    "copy_example",
    "coverage_map",
    "decode_answer",
    "diff_plans",
    "doctor",
    "explain_rule",
    "export",
    "finalize_review",
    "format_plan",
    "invocation_failure",
    "load_plan",
    "plan",
    "prepare_attachment",
    "prepare_review",
    "preview_batch",
    "preview_remediation",
    "publish_remediation",
    "registered_kinds",
    "run",
    "verify_evidence",
    "workflow_settings",
]
