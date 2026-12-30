# SPDX-License-Identifier: AGPL-3.0-only
"""ODFA11y's application API: explicit decisions, guarded workflows and typed results."""

from odfa11y.application import (
    AuditInput,
    AuditResult,
    ComparisonResult,
    ExportResult,
    PlanCheck,
    PlanDiff,
    PlanResult,
    VerificationResult,
    check_plan,
    compare,
    diff_plans,
    doctor,
    export,
    format_plan,
    plan,
    verify_evidence,
)
from odfa11y.application import (
    audit as _audit,
)
from odfa11y.application import (
    remediate as _remediate,
)
from odfa11y.application import (
    run as _run,
)
from odfa11y.application.batch import BatchPreview, BulkPlan, bulk_plan, preview_batch
from odfa11y.application.batch import batch as _batch
from odfa11y.application.detached import finalize_review, prepare_attachment, prepare_review
from odfa11y.application.doctor import DoctorResult
from odfa11y.application.io_errors import (
    OutputReceipt,
    check_report_destination,
    copy_example,
    publish_output,
    write_report,
)
from odfa11y.application.native import NativeTools
from odfa11y.application.settings import WorkflowSettings, workflow_settings
from odfa11y.application.tools import Tools
from odfa11y.batch import BatchRecord
from odfa11y.decisions import Decision, DecisionKind, DecisionScope, OpenDecision, decode_answer
from odfa11y.errors import (
    DocumentRefusal,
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
from odfa11y.report import Location, Report, SarifOptions, render_json, render_sarif
from odfa11y.report.command import InvocationFailure, invocation_failure
from odfa11y.report.sarif import sarif_failure
from odfa11y.rules.coverage import coverage_map, explain_rule
from odfa11y.run.record import (
    PrivateValidatorReportError,
    RunInterrupted,
    RunOutputFailure,
    RunRecord,
    SealedRunInterruption,
    SealedRunSyncFailure,
    StageResult,
)
from odfa11y.status import (
    Crashed,
    GateFailed,
    NotApplicable,
    OutcomeKind,
    Passed,
    Profile,
    Refused,
    Skipped,
    WarningPolicy,
    combine_statuses,
)
from odfa11y.targets import Fingerprint, Target, TargetPath
from odfa11y.version import __version__

__all__ = [
    "AuditInput",
    "AuditResult",
    "BatchPreview",
    "BatchRecord",
    "BulkPlan",
    "ComparisonResult",
    "Crashed",
    "Decision",
    "DecisionKind",
    "DecisionScope",
    "DoctorResult",
    "DocumentRefusal",
    "ExportResult",
    "Fingerprint",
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
    "Refused",
    "RemediationResult",
    "Remedy",
    "RemedyAction",
    "Report",
    "ReviewAssessmentFailure",
    "ReviewAssessmentIds",
    "RunInterrupted",
    "RunOutputFailure",
    "RunRecord",
    "SarifOptions",
    "SealedRunInterruption",
    "SealedRunSyncFailure",
    "Skipped",
    "SourceBinding",
    "Stage",
    "StageResult",
    "Step",
    "StepState",
    "Target",
    "TargetPath",
    "ToolFailure",
    "ToolUnavailable",
    "Tools",
    "VerificationResult",
    "WarningPolicy",
    "WorkflowSettings",
    "__version__",
    "audit",
    "batch",
    "bulk_plan",
    "check_plan",
    "check_report_destination",
    "combine_statuses",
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
    "publish_output",
    "registered_kinds",
    "remediate",
    "render_json",
    "render_sarif",
    "run",
    "sarif_failure",
    "verify_evidence",
    "workflow_settings",
    "write_report",
]

audit = _audit
remediate = _remediate
run = _run


batch = _batch
