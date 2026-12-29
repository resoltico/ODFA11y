# SPDX-License-Identifier: AGPL-3.0-only
"""Compose raw native validation with the independent XML interpreter."""

from pathlib import Path

from odfa11y.native.tools import VeraPdf
from odfa11y.native.verapdf import Validator, run_verapdf
from odfa11y.pdf.audit import observe_pdf_identity
from odfa11y.pdf.validation import (
    MAX_REPORT_BYTES,
    PdfTarget,
    ValidationJob,
    VeraPdfResult,
    add_verapdf_findings,
    parse_validation,
)
from odfa11y.report import Report, ReportKind
from odfa11y.tool_timeout import Timeout


def validate_pdfua(
    pdf: str | Path,
    *,
    tool: VeraPdf,
    target: PdfTarget,
    timeout: float = Timeout.DEFAULT,
    validator: Validator = run_verapdf,
) -> VeraPdfResult:
    """Interpret one completed invocation without discovering or identifying tools again."""
    timeout = Timeout(timeout)
    job = ValidationJob.for_file(pdf)
    output = validator(
        job.path,
        tool=tool,
        timeout=timeout,
        max_report_bytes=MAX_REPORT_BYTES,
        flavour=target.value,
    )
    return parse_validation(
        output.xml,
        job=job,
        target=target,
        identity=tool.identity,
        returncode=output.returncode,
        stderr=output.diagnostics,
    )


def check_pdfua(
    pdf: str | Path,
    *,
    subject: str,
    tool: VeraPdf,
    target: PdfTarget,
    timeout: float = Timeout.DEFAULT,
    validator: Validator = run_verapdf,
) -> tuple[Report, VeraPdfResult]:
    """Return findings and parsed XML from the already resolved validator."""
    report = Report(kind=ReportKind.PDF_VALIDATION, subject=subject, _sources=(Path(pdf),))
    result = validate_pdfua(pdf, tool=tool, target=target, timeout=timeout, validator=validator)
    add_verapdf_findings(report, result)
    observe_pdf_identity(Path(pdf), report)
    return report, result
