# SPDX-License-Identifier: AGPL-3.0-only
"""Construct typed assurance records for evidence publication tests."""

from dataclasses import replace

from odfa11y.batch.record import BatchItemResult
from odfa11y.errors import DocumentRefusal, PlanError, ToolFailure
from odfa11y.evidence.failure import RecordedFailure
from odfa11y.families.text import SPEC
from odfa11y.odf import Detection, Layout
from odfa11y.odf.kinds import KINDS
from odfa11y.pdf.audit import PdfMeasurements
from odfa11y.plans.fidelity import Pagination
from odfa11y.progress import Stage
from odfa11y.report import Report
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from odfa11y.run.record import ReviewQuestion, RunRecord, StageResult
from odfa11y.status import (
    GateFailed,
    OutcomeKind,
    Passed,
    Profile,
    Refused,
    Skipped,
    SkipReason,
    WarningPolicy,
)


def document_detection() -> Detection:
    kind = KINDS["application/vnd.oasis.opendocument.text"]
    return Detection(
        kind=kind,
        layout=Layout.PACKAGE,
        odf_version="1.4",
        media_type=kind.media_type,
        declared_by="mimetype",
        manifest_media_type=kind.media_type,
        body_element="office:text",
        extension=".odt",
    )


def record(*, status: str = "passed", failed_stage: str | None = None) -> RunRecord:
    """Build evidence with real findings, facts and an optional failed gate.

    Returns
    -------
    RunRecord
        A typed pipeline record, ready for publication or review rendering.

    """
    report = Report[object](
        kind=ReportKind.PDF, subject="doc.pdf", facts=(PdfMeasurements(page_count=2),)
    )
    report.raise_(rules.PDF006, "No title display.")
    stages = [
        StageResult(Stage.AUDIT_PDF, Passed(report)),
        StageResult(Stage.VALIDATE_PDF, Skipped(SkipReason.PROFILE)),
    ]
    if status == "failed":
        name = Stage(failed_stage or Stage.REMEDIATE)
        index = next((i for i, stage in enumerate(stages) if stage.name == name), None)
        if index is None:
            stages.append(StageResult(name, Refused(DocumentRefusal("Controlled refusal"))))
        else:
            stages[index] = replace(
                stages[index], outcome=Refused(DocumentRefusal("Controlled refusal"))
            )
    return RunRecord(
        document=document_detection(),
        source_name="doc.odt",
        source_sha256="0" * 64,
        fidelity_policy=Pagination.SAME(),
        profile=Profile.PDF,
        stages=tuple(stages),
        human_review=tuple(ReviewQuestion(item.key, item.text) for item in SPEC.review_items),
        _sealed_outcome=OutcomeKind.ERRORS if status == "failed" else OutcomeKind.PASSED,
        _sealed_failed_stage=Stage(failed_stage or Stage.REMEDIATE) if status == "failed" else None,
    )


def batch_item(identity: str, status: int):
    """Build aggregate inputs from actual report gates and typed preparation failures."""

    if status in (3, 4):
        error = (
            ToolFailure("Controlled execution failure")
            if status == 3
            else PlanError("Controlled plan failure")
        )
        return BatchItemResult(identity, RecordedFailure.observe(error.as_record()), _started=True)
    result = record()
    report = Report(kind=ReportKind.ODF, subject="fixture.odt")
    if status == 1:
        report.raise_(rules.LINK001)
    elif status == 2:
        report.raise_(rules.PKG001)
    outcome = GateFailed(report) if status else Passed(report)
    result = replace(
        result,
        profile=Profile.PRODUCTION,
        warning_policy=WarningPolicy.STRICT,
        stages=(StageResult(Stage.AUDIT_REMEDIATED, outcome),),
        _sealed_outcome=outcome.outcome_kind(True),
        _sealed_failed_stage=Stage.AUDIT_REMEDIATED if status else None,
    )
    return BatchItemResult(identity, result, _started=True)
