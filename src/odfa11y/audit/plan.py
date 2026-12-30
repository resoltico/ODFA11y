# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare source-bound plans from the first-class questions an audit leaves open."""

import tempfile
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from odfa11y.audit.engine import BLOCKING_RULES, audit_document
from odfa11y.audit.questions import available_questions
from odfa11y.capture import CapturedSource, capture_source
from odfa11y.decisions import OpenDecision
from odfa11y.errors import PackageError
from odfa11y.odf import OdfDocument, Use
from odfa11y.plans import Plan, render_plan
from odfa11y.report import Report
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from odfa11y.targets import TargetPath


def plan_blockers(report: Report) -> Report | None:
    """Select findings that prevent a safe reviewed plan.

    Returns
    -------
    Report | None
        An independent blocker report, or None when source planning is established.

    """
    findings = [finding for finding in report.findings if finding.rule in BLOCKING_RULES]
    return (
        Report(kind=report.kind, subject=report.subject, findings=findings, _sources=report.sources)
        if findings
        else None
    )


def prepare_plan(
    source: str | Path,
    *,
    include_all: bool = False,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[Report, str | None]:
    """Audit and print a bound header with disabled typed human answers.

    Returns
    -------
    tuple[Report, str | None]
        The source report and plan template, or no template for blocked inputs.

    """
    source = Path(source)
    try:
        with (
            tempfile.TemporaryDirectory(prefix="odfa11y-plan-") as directory,
            capture_source(source, directory=Path(directory), checkpoint=checkpoint) as captured,
        ):
            return _prepare_captured(
                source, captured, include_all=include_all, checkpoint=checkpoint
            )
    except (OSError, PackageError) as exc:
        report = Report(kind=ReportKind.ODF, subject=str(source), _sources=(source,))
        report.raise_(rules.PKG001, f"Cannot capture source for planning: {exc}")
        return report, None


def _prepare_captured(
    source: Path,
    captured: CapturedSource,
    *,
    include_all: bool,
    checkpoint: Callable[[], None] | None,
) -> tuple[Report, str | None]:
    document = OdfDocument.open(captured.path)
    report = audit_document(document, subject=str(source), source=source)
    if checkpoint is not None:
        checkpoint()
    report.subject, report.sources = str(source), (source,)
    if plan_blockers(report) is not None:
        return report, None
    document.require(Use.PLAN)
    header = Plan.for_source(captured).header
    raised_targets: dict[str, set[TargetPath]] = defaultdict(set)
    if not include_all:
        for question in report.decisions:
            if question.target is not None:
                raised_targets[question.kind.id].add(question.target.path)
    if checkpoint is not None:
        checkpoint()
    available = available_questions(document, None if include_all else raised_targets)
    contexts = {(item.kind.id, item.target): item.context for item in available}
    questions = tuple(
        replace(
            question, context=contexts.get((question.kind.id, question.target), question.context)
        )
        if question.target is not None
        else question
        for question in report.decisions
    )
    raised = {_key(question) for question in questions}
    optional = (
        tuple(question for question in available if _key(question) not in raised)
        if include_all
        else ()
    )
    if checkpoint is not None:
        checkpoint()
    return report, render_plan(header, questions, findings=report.findings, optional=optional)


def _key(question: OpenDecision) -> tuple[str, str | None]:
    return question.kind.id, question.target.path if question.target else None
