# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare one captured, parsed run before creating user-visible output."""

import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path

from odfa11y.application.native import NativeTools
from odfa11y.application.settings import (
    WorkflowSettings,
    execution_settings,
    require_native_family,
    require_native_office_version,
)
from odfa11y.application.tools import Tools
from odfa11y.budget import Budget, Cancelled
from odfa11y.capture import CapturedSource, capture_source
from odfa11y.errors import InvalidOption, IoFailure
from odfa11y.evidence import require_free_directory
from odfa11y.families import require_spec
from odfa11y.native.tools import ResolvedTools
from odfa11y.odf import OdfDocument, Use
from odfa11y.pdf.validation import PdfTarget
from odfa11y.plans import Plan
from odfa11y.progress import ProgressDelivery, ProgressObserver, Step, step
from odfa11y.publish import require_file_destination
from odfa11y.remediate.catalogue import load_plan
from odfa11y.remediate.compile import compile_decisions
from odfa11y.run.engine import execute
from odfa11y.run.record import (
    RunProvenance,
    RunRecord,
    SealedRunCleanupFailure,
    SealedRunInterruption,
    SealedRunOutputError,
)
from odfa11y.run.state import RunState
from odfa11y.status import CommitObservation, Profile, WarningPolicy
lazy from odfa11y.evidence.review_sheet import render_review


def run(
    source: str | Path,
    plan: Plan | str | Path,
    output_dir: str | Path,
    *,
    settings: WorkflowSettings | None = None,
    tools: Tools | None = None,
    profile: Profile | None = None,
    warning_policy: WarningPolicy | None = None,
    pdf_target: PdfTarget | None = None,
    private_validator_report: Path | None = None,
    wall_time: float | None = None,
    evidence_bytes: int | None = None,
    observer: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> RunRecord:
    """Validate preparation, then execute and publish an artifact-driven run."""
    selected = execution_settings(
        settings,
        profile=profile,
        warning_policy=warning_policy,
        pdf_target=pdf_target,
        tools=tools,
        wall_time=wall_time,
        evidence_bytes=evidence_bytes,
    )
    profile, warning_policy = selected.profile, selected.warning_policy
    pdf_target = selected.execution_pdf_target
    budget = Budget(selected.wall_time, selected.evidence_bytes, checkpoint=checkpoint)
    budget.check_time()
    provenance = RunProvenance.capture()
    operations = (native_tools or NativeTools()).bind(checkpoint)
    selection = selected.tools
    delivery = ProgressDelivery(observer)
    try:
        result = _run_with_tools(
            source,
            plan,
            output_dir,
            profile=profile,
            warning_policy=warning_policy,
            pdf_target=pdf_target,
            private_validator_report=private_validator_report,
            budget=budget,
            provenance=provenance,
            observer=delivery,
            native_tools=operations,
            resolve_tools=lambda: selection.resolve(
                libreoffice=profile >= Profile.PDF,
                verapdf=profile is Profile.PRODUCTION,
                native_tools=operations,
                budget=budget,
                locale=provenance.locale,
            ),
        )
    except (SealedRunOutputError, SealedRunInterruption) as error:
        if isinstance(error, SealedRunOutputError):
            try:
                budget.check_cancellation()
            except Cancelled as stop:
                failure = error.outcome.failure
                error.outcome = replace(
                    error.outcome,
                    failure=replace(
                        failure, problems=(*failure.problems, stop.as_record().message)
                    ),
                )
        error.record = replace(error.record, _progress_failures=tuple(delivery.failures))
        raise
    return replace(result, _progress_failures=tuple(delivery.failures))


def _run_with_tools(
    source: str | Path,
    plan: Plan | str | Path,
    output_dir: str | Path,
    *,
    profile: Profile,
    observer: ProgressObserver | None,
    native_tools: NativeTools,
    resolve_tools: Callable[[], ResolvedTools],
    provenance: RunProvenance,
    warning_policy: WarningPolicy = WarningPolicy.REVIEW,
    pdf_target: PdfTarget = PdfTarget.UA1,
    private_validator_report: Path | None = None,
    captured_source: CapturedSource | None = None,
    batch_binding: str | None = None,
    budget: Budget | None = None,
) -> RunRecord:
    """Prepare each item in run order using its use case's shared tool resolution."""
    operations = native_tools
    budget = budget or Budget()
    target = Path(output_dir)
    record = None
    committed_failure = None
    try:
        with ExitStack() as lifetime, tempfile.TemporaryDirectory(prefix="odfa11y-run-") as scratch:
            work = Path(scratch)
            with step(observer, Step.PREPARE):
                budget.check_time()
                require_free_directory(target)
                if private_validator_report is not None:
                    _check_private_report(private_validator_report, target, profile)
                selected = _load_run_plan(plan, budget)
                captured = captured_source or lifetime.enter_context(
                    capture_source(Path(source), checkpoint=budget.check_time)
                )
                document = OdfDocument.open(captured.path)
                document.require(Use.AUDIT)
                family = require_spec(document.kind)
                require_native_family(pdf_target, family.family)
                resolved = resolve_tools()
                office = resolved.libreoffice
                require_native_office_version(
                    pdf_target, office.identity.version if office else None
                )
                decisions = compile_decisions(
                    document, selected, source_sha256=captured.digest, checkpoint=budget.checkpoint
                )
                budget.check_time()
                state = RunState(
                    captured,
                    document,
                    selected,
                    decisions,
                    family,
                    resolved,
                    operations,
                    profile,
                    observer,
                    work,
                    provenance,
                    warning_policy,
                    pdf_target,
                    private_validator_report,
                    batch_binding,
                    budget,
                )
            try:
                record = execute(state, target, render_review=render_review)
            except (SealedRunOutputError, SealedRunInterruption) as error:
                committed_failure = error
    except (OSError, KeyboardInterrupt) as error:
        if committed_failure is not None:
            raise committed_failure from error
        if record is not None:
            if isinstance(error, KeyboardInterrupt):
                private_commit = (
                    CommitObservation.COMMITTED
                    if private_validator_report is not None
                    else CommitObservation.NOT_REQUESTED
                )
                raise SealedRunInterruption(
                    record, str(target), requested_private_commit=private_commit
                ) from error
            raise SealedRunCleanupFailure(record, str(target)) from error
        if isinstance(error, OSError):
            raise IoFailure.from_oserror(error) from error
        raise
    if committed_failure is not None:
        raise committed_failure
    if record is None:
        message = "Run execution returned without an evidence record."
        raise RuntimeError(message)
    return record


def _load_run_plan(plan: Plan | str | Path, budget: Budget) -> Plan:
    if isinstance(plan, Plan):
        return plan
    if budget.checkpoint is not None:
        return load_plan(plan, checkpoint=budget.check_time)
    return load_plan(plan)


def _check_private_report(path: Path, target: Path, profile: Profile) -> None:
    if profile is not Profile.PRODUCTION or path.resolve().is_relative_to(target.resolve()):
        message = "A private validator report requires production and a separate output directory."
        raise InvalidOption(message)
    if not path.parent.is_dir():
        message = "Select an existing private directory for raw validator output."
        raise InvalidOption(message)
    require_file_destination(path)
