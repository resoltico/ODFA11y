# SPDX-License-Identifier: AGPL-3.0-only
"""Batch application use case."""

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import FileTarget, translate_io
from odfa11y.application.native import NativeTools
from odfa11y.application.plan import PlanDiff, answer_delta, check_plan, plan
from odfa11y.application.run import _run_with_tools
from odfa11y.application.settings import (
    WorkflowSettings,
    execution_settings,
    require_execution_options,
)
from odfa11y.application.tools import Tools, executable_digest
from odfa11y.batch.batch_file import MAX_BATCH_BYTES, ItemOptions, load_batch_file, preflight
from odfa11y.batch.execute import execute as execute_batch
from odfa11y.batch.journal import digest_of
from odfa11y.batch.record import BatchRecord
from odfa11y.budget import Budget, BudgetExceeded
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import Failure, IoFailure, OdfA11yError, OutputOccupied, Remedy, RemedyAction
from odfa11y.native.tools import ResolvedTools
from odfa11y.pdf.validation import PdfTarget
from odfa11y.plans import Plan
from odfa11y.progress import ProgressDelivery, ProgressObserver
from odfa11y.publish import (
    CommittedOutputFailure,
    PublicationInterruption,
    publish_directory,
    staging_sibling,
)
from odfa11y.remediate.catalogue import load_plan
from odfa11y.report.command import invocation_failure
from odfa11y.run.record import RUN_CONTRACT, RunProvenance
from odfa11y.status import CommitObservation, OutcomeKind, Profile, WarningPolicy, combine_statuses
from odfa11y.tool_timeout import Timeout


@translate_io
def batch(
    batch_file: str | Path,
    output_dir: str | Path,
    *,
    settings: WorkflowSettings | None = None,
    tools: Tools | None = None,
    profile: Profile | None = None,
    warning_policy: WarningPolicy | None = None,
    pdf_target: PdfTarget | None = None,
    resume: bool = False,
    wall_time: float | None = None,
    evidence_bytes: int | None = None,
    observer: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> BatchRecord:
    """Execute independent batch-file items and retain their actual outcomes."""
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
    resolution: ResolvedTools | OdfA11yError | None = None

    def resolve_tools() -> ResolvedTools:
        nonlocal resolution
        if resolution is None:
            try:
                resolution = selection.resolve(
                    libreoffice=profile >= Profile.PDF,
                    verapdf=profile is Profile.PRODUCTION,
                    native_tools=operations,
                    budget=budget,
                    locale=provenance.locale,
                )
            except BudgetExceeded:
                raise
            except OdfA11yError as error:
                resolution = error
            except OSError as error:
                resolution = IoFailure.from_oserror(error)
        if isinstance(resolution, OdfA11yError):
            raise resolution.with_traceback(None)
        return resolution

    def identities():
        return {
            "profile": profile.value,
            "warning_policy": warning_policy.value,
            "pdf_target": pdf_target.value,
            "tools": _tool_fingerprint(resolve_tools),
            "timeout": float(selection.timeout),
            "run_contract": RUN_CONTRACT,
            "provenance_sha256": digest_of(record_dict(provenance)),
        }

    def check_item(item: ItemOptions) -> None:
        # Manifest item options are explicit overrides, unlike inherited workflow values.
        explicit = {
            name for name in ("timeout", "warning_policy") if getattr(item, name) is not None
        }
        require_execution_options(selected, explicit)

    delivery = ProgressDelivery(observer)
    result = execute_batch(
        batch_file,
        output_dir,
        profile=profile,
        warning_policy=warning_policy,
        options=identities,
        resume=resume,
        budget=budget,
        check_item=check_item,
        runner=lambda source, plan, target, binding, item_observer, item: _run_with_tools(
            source.identity.path,
            plan,
            target,
            resolve_tools=lambda: (
                replace(resolve_tools(), timeout=Timeout(item.timeout))
                if item.timeout is not None
                else resolve_tools()
            ),
            profile=profile,
            warning_policy=item.warning_policy or warning_policy,
            pdf_target=pdf_target,
            observer=item_observer,
            native_tools=operations,
            captured_source=source,
            provenance=provenance,
            batch_binding=binding,
            budget=budget,
        ),
        on_progress=delivery,
    )
    return replace(result, _progress_failures=tuple(delivery.failures))


def _tool_fingerprint(resolve: Callable[[], ResolvedTools]) -> str:
    try:
        resolved = resolve()
    except BudgetExceeded:
        raise
    except OdfA11yError as error:
        return error.code
    return digest_of({
        name: {
            "executable": tool.executable,
            "identity": record_dict(tool.identity),
            "sha256": executable_digest(tool.executable),
        }
        for name, tool in (("libreoffice", resolved.libreoffice), ("verapdf", resolved.verapdf))
        if tool is not None
    })


@dataclass(frozen=True, slots=True)
class BulkPlan:
    """Ordered result of bulk source planning."""

    written: tuple[str, ...]
    refused: tuple[str, ...]
    failure: Failure | None = None
    schema_version: Literal[2] = field(default=2, init=False)

    _commit: CommitObservation = CommitObservation.COMMITTED

    @property
    def commit_observation(self) -> CommitObservation:
        """Return whether the plans directory was published."""
        return self._commit

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Return a refusal status when a source could not be planned."""
        if self.failure is not None:
            return self.failure.outcome_kind
        return OutcomeKind.ERRORS if self.refused else OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the bulk planning outcomes."""
        return record_dict(self)


@translate_io
def bulk_plan(
    batch_file: Path, destination: Path, *, checkpoint: Callable[[], None] | None = None
) -> BulkPlan:
    """Prepare a separate, atomically populated directory of unanswered plans."""
    with capture_source(batch_file, limit=MAX_BATCH_BYTES, checkpoint=checkpoint) as manifest:
        items = load_batch_file(manifest.path, base=batch_file.parent)
    preflight(batch_file, destination, items)
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = staging_sibling(destination)
    stage.mkdir()
    written = []
    refused = []
    try:
        for item in items:
            output = stage / f"{item.id}.toml"
            result = plan(item.source, output=FileTarget(output), checkpoint=checkpoint)
            if result.representation is None:
                refused.append(item.id)
            elif result.representation.outcome_kind is OutcomeKind.PASSED:
                written.append(item.id)
            else:
                representation = result.representation
                failure = representation.failure or (
                    representation.output.failure if representation.output is not None else None
                )
                return BulkPlan((), tuple(refused), failure, _commit=CommitObservation.UNPUBLISHED)
        try:
            if checkpoint is not None:
                publish_directory(stage, destination, exclusive=True, checkpoint=checkpoint)
            else:
                publish_directory(stage, destination, exclusive=True)
        except CommittedOutputFailure as error:
            return BulkPlan(tuple(written), tuple(refused), error.as_record())
        except OutputOccupied as error:
            failure = replace(
                error.as_record(),
                remedy=Remedy(RemedyAction.CHOOSE_BATCH_ROOT, destination.name),
            )
            return BulkPlan((), tuple(refused), failure, _commit=CommitObservation.UNPUBLISHED)
        except PublicationInterruption as error:
            failure = Failure("bulk-plan-interrupted", str(error), OutcomeKind.EXECUTION_FAILURE)
            return BulkPlan(tuple(written), tuple(refused), failure)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return BulkPlan(tuple(written), tuple(refused))


@dataclass(frozen=True, slots=True)
class BatchAnswerPreview:
    """An independently checked item or its preparation failure."""

    id: str
    delta: PlanDiff | None
    failure: Failure | None


@dataclass(frozen=True, slots=True)
class BatchPreview:
    """Source-bound answer previews in manifest order."""

    items: tuple[BatchAnswerPreview, ...]
    schema_version: Literal[1] = field(default=1, init=False)

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Combine per-item preparation outcomes."""
        return combine_statuses(item.failure.outcome_kind for item in self.items if item.failure)

    def as_dict(self) -> JsonObject:
        """Serialize the preview without creating output files."""
        return record_dict(self)


@translate_io
def preview_batch(
    batch_file: Path, *, checkpoint: Callable[[], None] | None = None
) -> BatchPreview:
    """Check all plan bindings and compare their answers with an unanswered plan."""
    with capture_source(batch_file, limit=MAX_BATCH_BYTES, checkpoint=checkpoint) as manifest:
        items = load_batch_file(manifest.path, base=batch_file.parent)
    previews = []
    for item in items:
        if checkpoint is not None:
            checkpoint()
        try:
            reviewed = load_plan(item.plan)
            check_plan(item.source, reviewed, checkpoint=checkpoint)
        except (OSError, OdfA11yError) as error:
            failure = IoFailure.from_oserror(error) if isinstance(error, OSError) else error
            previews.append(BatchAnswerPreview(item.id, None, invocation_failure(failure).error))
        else:
            unanswered = Plan(reviewed.header)
            previews.append(BatchAnswerPreview(item.id, answer_delta(unanswered, reviewed), None))
    return BatchPreview(tuple(previews))
