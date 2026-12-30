# SPDX-License-Identifier: AGPL-3.0-only
"""Capture one batch identity and reconcile each independent durable outcome."""

import shutil
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from filelock import FileLock
from filelock import Timeout as LockTimeout

from odfa11y.batch.batch_file import (
    MAX_BATCH_BYTES,
    BatchItem,
    ItemOptions,
    load_batch_file,
    preflight,
)
from odfa11y.batch.journal import (
    MAX_JOURNAL_RECORD,
    CompletedRun,
    VerifiedEvidence,
    digest_of,
    read_terminal,
    terminal,
    verified_run,
    write_json,
)
from odfa11y.batch.record import (
    BatchItemResult,
    BatchItemSummary,
    BatchRecord,
    BatchSummary,
    JournalWork,
)
from odfa11y.batch.summary import SummaryCheckpoint, observe_summary, publish_summary
from odfa11y.budget import Budget, BudgetExceeded, Cancelled, EvidenceBudgetExceeded
from odfa11y.capture import MAX_SOURCE_BYTES, CapturedSource, capture_source
from odfa11y.contracts import JsonObject, record_dict
from odfa11y.errors import (
    Failure,
    IoFailure,
    OdfA11yError,
    OutputOccupied,
    PackageError,
    Remedy,
    RemedyAction,
)
from odfa11y.evidence.failure import RecordedFailure
from odfa11y.evidence.manifest import read_evidence_json
from odfa11y.evidence.redact import Redactor
from odfa11y.plans import MAX_PLAN_BYTES
from odfa11y.progress import ProgressObserver, Step, StepState, step
from odfa11y.publish import (
    CommittedOutputFailure,
    PublicationInterruption,
    publish_directory,
)
from odfa11y.run.record import RunRecord
from odfa11y.status import CommitObservation, OutcomeKind, Profile, WarningPolicy

MAX_CAPTURE_BYTES = 1024 * 1024 * 1024
JOURNAL_CONTRACT = "schema-diagnostics-journal"

type ItemCheck = Callable[[ItemOptions], None]

type ItemRunner = Callable[
    [CapturedSource, Path, Path, str, ProgressObserver | None, ItemOptions], RunRecord
]


@dataclass(frozen=True, slots=True)
class PreparedItem:
    item: BatchItem
    source: CapturedSource | None
    plan: CapturedSource | None
    refusal: RecordedFailure | None = None

    def identity(self) -> JsonObject:
        return {
            "id": self.item.id,
            "source": self.source.digest if self.source else None,
            "plan": self.plan.digest if self.plan else None,
            "refusal": record_dict(self.refusal) if self.refusal else None,
        }


@dataclass(frozen=True, slots=True)
class _Execution:
    output: Path
    journal: Path
    shape: JsonObject
    runner: ItemRunner
    observer: ProgressObserver | None
    budget: Budget
    identity: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "identity", digest_of(self.shape))

    def project_summary(self, record: BatchRecord) -> BatchSummary:
        """Project one observed checkpoint after initialization or resume matching."""
        if (
            record._root_commit is not CommitObservation.COMMITTED
            or record._blocked
            or record.unmeasured_ids
        ):
            message = "A batch summary requires an established, fully observed checkpoint."
            raise RuntimeError(message)
        return BatchSummary(
            journal_sha256=self.identity,
            profile=record.profile,
            items=tuple(
                BatchItemSummary(
                    id=item.id,
                    error=item.error,
                    evidence=item.evidence,
                    failed_stage=item.failed_stage,
                    outcome_kind=item.outcome_kind,
                    status=item.status,
                )
                for item in record.items
            ),
            warning_policy=record.warning_policy,
            failure=record.failure,
            summary_failure=record.summary_failure,
            outcome_kind=record.outcome_kind,
            status=record.status,
            pending_ids=record.pending_ids,
            remaining_ids=record.remaining_ids,
            recovery=record.recovery,
        )


@dataclass(frozen=True, slots=True)
class _Promotion:
    directory: Path
    evidence: VerifiedEvidence
    receipt: CompletedRun | None

    @property
    def completed(self) -> CompletedRun:
        return self.evidence.completed


@dataclass(frozen=True, slots=True)
class _ItemCheckpoint:
    result: BatchItemResult
    terminal: CompletedRun | RecordedFailure | None = None
    terminal_evidence: VerifiedEvidence | None = None
    promotion: _Promotion | None = None
    journal_work: JournalWork | None = None

    @property
    def byte_count(self) -> int:
        retained = self.promotion.evidence if self.promotion else self.terminal_evidence
        return retained.byte_count if retained else 0


@dataclass(frozen=True, slots=True)
class _CheckpointScan:
    items: tuple[_ItemCheckpoint, ...] = ()
    blocker: RecordedFailure | None = None
    stopped: KeyboardInterrupt | BudgetExceeded | None = None
    unmeasured_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _BatchStop:
    failure: RecordedFailure
    interrupted: bool
    blocked: bool


@dataclass(slots=True)
class _SummaryPhase:
    """The established checkpoint and observed visibility of its summary."""

    record: BatchRecord
    initial: bool = False
    write: bool = True
    summary: BatchSummary | None = None
    commit: CommitObservation = CommitObservation.NOT_REQUESTED


def execute(
    batch_file: str | Path,
    output_dir: str | Path,
    *,
    on_progress: ProgressObserver | None = None,
    runner: ItemRunner,
    check_item: ItemCheck,
    profile: Profile,
    warning_policy: WarningPolicy,
    options: Callable[[], JsonObject],
    resume: bool = False,
    budget: Budget,
) -> BatchRecord:
    """Retain completed runs and preparation refusals through failure or interruption."""
    batch_file, output = Path(batch_file), Path(output_dir)
    result = None
    try:
        with ExitStack() as lifetime:
            captured = lifetime.enter_context(
                capture_source(batch_file, limit=MAX_BATCH_BYTES, checkpoint=budget.check_time)
            )
            items = load_batch_file(captured.path, base=batch_file.parent)
            preflight(batch_file, output, items, resume=resume)
            budget.check_time()
            journal = output / ".journal"
            previous = None
            if resume:
                _check_journal(journal)
                _own(lifetime, journal)
                previous = _read_identity(journal)
            prepared = _capture(items, output, lifetime, budget, check_item)
            shape: JsonObject = {
                "contract": JOURNAL_CONTRACT,
                "manifest": captured.digest,
                "options": options(),
                "items": [item.identity() for item in prepared],
            }
            budget.check_time()
            if resume:
                _require_identity(shape, previous)
            run = _Execution(output, journal, shape, runner, on_progress, budget)
            record = BatchRecord(profile, warning_policy=warning_policy)
            if resume:
                record = replace(record, _root_commit=CommitObservation.COMMITTED)
            else:
                pending = replace(record, items=tuple(BatchItemResult(item.id) for item in items))
                record = _initialize(
                    run, pending, lifetime, lambda: preflight(batch_file, output, items)
                )
            result = (
                record
                if record.failure is not None
                else _execute_items(run, prepared, record, resume=resume)
            )
    except (OSError, OdfA11yError, KeyboardInterrupt) as error:
        if result is None:
            raise
        return _after_batch_cleanup(result, output, error, checkpoint=budget.checkpoint)
    return result


def _own(lifetime: ExitStack, journal: Path) -> None:
    try:
        lifetime.enter_context(FileLock(journal / "owner.lock", timeout=0, mode=0o600))
    except LockTimeout as error:
        message = "Another invocation owns this batch journal."
        raise OutputOccupied(message) from error


def _check_journal(journal: Path) -> None:
    if journal.is_symlink() or not journal.is_dir():
        message = "No current batch journal exists at the requested resume output."
        raise OutputOccupied(message)


def _initialize(
    run: _Execution,
    record: BatchRecord,
    lifetime: ExitStack,
    recheck: Callable[[], None],
) -> BatchRecord:
    """Prepare a resumable checkpoint before making the batch root visible."""
    commit = CommitObservation.UNPUBLISHED
    try:
        run.output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".odfa11y-batch-", dir=run.output.parent) as scratch:
            staged = Path(scratch) / "batch"
            journal = staged / ".journal"
            journal.mkdir(parents=True)
            write_json(journal / "batch.json", run.shape, limit=MAX_JOURNAL_RECORD)
            run.budget.check_time()
            recheck()
            try:
                if run.budget.checkpoint is not None:
                    publish_directory(
                        staged, run.output, exclusive=True, checkpoint=run.budget.check_time
                    )
                else:
                    publish_directory(staged, run.output, exclusive=True)
            except CommittedOutputFailure, PublicationInterruption:
                commit = CommitObservation.COMMITTED
                raise
            commit = CommitObservation.COMMITTED
        # Acquire the journal lock after rename. A resume that wins this
        # gap owns the checkpoint, including when startup stops here.
        _own(lifetime, run.journal)
        _require_identity(run.shape, _read_identity(run.journal))
        run.budget.check_cancellation()
    except (OSError, OdfA11yError, KeyboardInterrupt) as error:
        if isinstance(error, OutputOccupied) and commit is CommitObservation.UNPUBLISHED:
            remedy = Remedy(RemedyAction.CHOOSE_BATCH_ROOT, run.output.name)
            raise OutputOccupied(error.message, remedy=remedy) from error
        stop = _observe_stop(error, run.output)
        return replace(
            record,
            failure=stop.failure,
            _interrupted=stop.interrupted,
            _root_commit=commit,
            _blocked=stop.blocked,
            _summary_commit=CommitObservation.NOT_REQUESTED,
        )
    return replace(record, _root_commit=commit)


def _after_batch_cleanup(
    result: BatchRecord,
    output: Path,
    error: OSError | OdfA11yError | KeyboardInterrupt,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> BatchRecord:
    stop = _observe_stop(error, output, checkpoint=checkpoint)
    cleanup_failure = replace(
        stop.failure, message=f"Batch cleanup failed. {stop.failure.message}", remedy=None
    )
    return replace(
        result,
        _cleanup_failure=cleanup_failure,
        _interrupted=result._interrupted or stop.interrupted,
        _blocked=result._blocked or stop.blocked,
    )


def _capture(
    items: tuple[BatchItem, ...],
    output: Path,
    lifetime: ExitStack,
    budget: Budget,
    check_item: ItemCheck,
) -> tuple[PreparedItem, ...]:
    remaining = MAX_CAPTURE_BYTES
    prepared = []
    for item in items:
        source = plan = None
        try:
            check_item(item.options)
            plan = lifetime.enter_context(
                capture_source(
                    item.plan, limit=min(MAX_PLAN_BYTES, remaining), checkpoint=budget.check_time
                )
            )
            remaining -= plan.path.stat().st_size
            source = lifetime.enter_context(
                capture_source(
                    item.source,
                    limit=min(MAX_SOURCE_BYTES, remaining),
                    checkpoint=budget.check_time,
                )
            )
            remaining -= source.path.stat().st_size
        except BudgetExceeded:
            raise
        except (OSError, OdfA11yError) as error:
            prepared.append(PreparedItem(item, source, plan, _failure(item, output, error)))
        else:
            prepared.append(PreparedItem(item, source, plan))
    return tuple(prepared)


def _read_identity(journal: Path) -> object:
    try:
        current, _ = read_evidence_json(journal / "batch.json", MAX_JOURNAL_RECORD)
    except (OSError, ValueError, RecursionError, PackageError) as error:
        message = "The batch journal identity is unreadable or unsupported."
        raise OutputOccupied(message) from error
    if not isinstance(current, dict) or current.get("contract") != JOURNAL_CONTRACT:
        message = "Unsupported batch journal contract. Choose a fresh batch output."
        raise OutputOccupied(message)
    return current


def _require_identity(expected: JsonObject, actual: object) -> None:
    if expected != actual:
        message = (
            "Batch bytes, options or execution context changed. Restore the original "
            "inputs, tools and locale or choose a fresh batch output."
        )
        raise OutputOccupied(message)


def _execute_items(
    run: _Execution,
    prepared: tuple[PreparedItem, ...],
    record: BatchRecord,
    *,
    resume: bool,
) -> BatchRecord:
    identity = run.identity
    completed = []
    checkpoints = None
    in_flight = None
    advanced = False
    admitted = False
    final_phase = None
    notify = run.observer
    try:
        scan = _project_remaining(run, identity, prepared, check_deadline=True)
        if scan.stopped is not None:
            return _finish_stopped(run, record, (), scan, error=scan.stopped, write_summary=False)
        checkpoints = scan.items
        if scan.blocker is not None:
            return _blocked_batch(record, tuple(item.result for item in checkpoints), scan.blocker)
        first_summary = not resume and _untouched(run)
        if not first_summary:
            record = _observe_summary(run, record, checkpoints)
        record = _start_items(run, record, checkpoints, first_summary=first_summary)
        admitted = True
        if record.summary_failure is not None:
            return record
        for item, checkpoint in zip(prepared, checkpoints, strict=True):
            run.budget.check_time()
            id_ = item.item.id
            in_flight = len(completed)
            with step(notify, Step.BATCH_ITEM, item=id_) as progress:
                observer = (
                    (lambda event, identity=id_: notify(replace(event, item=identity)))
                    if notify
                    else None
                )
                binding = digest_of({"batch": identity, "id": id_})
                run.budget.check_time()
                result = _process_item(run, item, checkpoint, binding, observer)
                advanced = advanced or checkpoint.terminal is None or bool(checkpoint.journal_work)
                completed.append(BatchItemResult(id_, result, _started=True))
                if isinstance(result, RecordedFailure):
                    progress.state = StepState.FAILED
        final_phase = _completed_summary(record, completed, write=not resume or advanced)
        return _observe_summary_phase(run, final_phase)
    except (KeyboardInterrupt, OdfA11yError, OSError) as error:
        offset = len(completed)
        if offset == len(prepared):
            phase = final_phase or _completed_summary(
                record, completed, write=not resume or advanced
            )
            return _stopped_summary(run, phase, error)
        prior = checkpoints[offset:] if checkpoints is not None else None
        remaining = _after_stop(
            run,
            identity,
            prepared[offset:],
            prior,
            refresh=in_flight == offset,
        )
        return _finish_stopped(
            run,
            record,
            tuple(completed),
            remaining,
            error=error,
            write_summary=admitted and (not resume or advanced or remaining.items != prior),
        )


def _completed_summary(
    record: BatchRecord, completed: list[BatchItemResult], *, write: bool
) -> _SummaryPhase:
    return _SummaryPhase(
        replace(record, items=tuple(completed), _complete=True, _summary_pending=False),
        write=write or record._summary_pending,
    )


def _start_items(
    run: _Execution,
    record: BatchRecord,
    checkpoints: tuple[_ItemCheckpoint, ...],
    *,
    first_summary: bool,
) -> BatchRecord:
    """Admit retained evidence before attempting any summary write."""
    if (retained := sum(checkpoint.byte_count for checkpoint in checkpoints)) > 0:
        run.budget.retain(retained)
    if first_summary:
        return _observe_summary_phase(run, _SummaryPhase(record, initial=True))
    return record


def _observe_summary(
    run: _Execution, record: BatchRecord, checkpoints: tuple[_ItemCheckpoint, ...]
) -> BatchRecord:
    items = tuple(checkpoint.result for checkpoint in checkpoints)
    final = all(item.status in {"recorded", "refused"} for item in items)
    expected = replace(record, items=items, _complete=final)
    summary = observe_summary(run.output, run.project_summary(expected))
    return replace(record, _summary_pending=summary is not SummaryCheckpoint.CURRENT)


def _finish_stopped(
    run: _Execution,
    record: BatchRecord,
    completed: tuple[BatchItemResult, ...],
    scan: _CheckpointScan,
    *,
    error: OSError | OdfA11yError | KeyboardInterrupt,
    write_summary: bool,
) -> BatchRecord:
    stop = _observe_stop(error, run.output, checkpoint=run.budget.checkpoint)
    failure = stop.failure
    conflict = scan.blocker
    if conflict is not None and conflict != failure:
        strongest = (
            failure.outcome_kind
            if failure.outcome_kind is OutcomeKind.EXECUTION_FAILURE
            else conflict.outcome_kind
        )
        failure = replace(
            conflict,
            outcome_kind=strongest,
            problems=(*conflict.problems, failure.message, *failure.problems),
        )
    observed = (*completed, *(checkpoint.result for checkpoint in scan.items))
    record = replace(record, _unmeasured_ids=scan.unmeasured_ids)
    if conflict is not None or stop.blocked:
        return _blocked_batch(replace(record, _interrupted=stop.interrupted), observed, failure)
    result = replace(
        record,
        items=observed,
        failure=failure,
        _interrupted=stop.interrupted,
        _journal_work=tuple(
            (checkpoint.result.id, checkpoint.journal_work)
            for checkpoint in scan.items
            if checkpoint.journal_work is not None
        ),
        _minimum_evidence_bytes=(
            error.required_bytes if isinstance(error, EvidenceBudgetExceeded) else None
        ),
    )
    if not write_summary or scan.unmeasured_ids:
        return replace(result, _summary_commit=CommitObservation.NOT_REQUESTED)
    return _observe_summary_phase(run, _SummaryPhase(replace(result, _summary_pending=True)))


def _blocked_batch(
    record: BatchRecord, items: tuple[BatchItemResult, ...], failure: RecordedFailure
) -> BatchRecord:
    """Keep the reconciled view in memory when the journal cannot safely advance."""
    return replace(
        record,
        items=items,
        failure=replace(failure, remedy=None),
        _blocked=True,
        _summary_commit=CommitObservation.NOT_REQUESTED,
    )


def _after_stop(
    run: _Execution,
    identity: str,
    pending: tuple[PreparedItem, ...],
    prior: tuple[_ItemCheckpoint, ...] | None,
    *,
    refresh: bool,
) -> _CheckpointScan:
    if prior is None:
        return _CheckpointScan(unmeasured_ids=tuple(item.item.id for item in pending))
    if not refresh:
        return _CheckpointScan(prior)
    # Only the in-flight item can have advanced since the matched scan.
    current = _project_remaining(run, identity, pending[:1])
    return replace(current, items=(*current.items, *prior[1:]))


def _untouched(run: _Execution) -> bool:
    """Whether startup still owns the first summary checkpoint."""
    # A concurrent resume may finish items before the publisher acquires
    # the lock. Preserve those results and any existing summary.
    return not (run.output / "batch.json").exists() and all(
        entry.name in {"batch.json", "owner.lock"} for entry in run.journal.iterdir()
    )


def _observe_summary_phase(run: _Execution, phase: _SummaryPhase) -> BatchRecord:
    """Observe preparation, an optional write, and the typed result of this phase."""
    try:
        phase.summary = run.project_summary(phase.record)
        if phase.write:
            checkpoint = None if phase.record._interrupted else run.budget.checkpoint
            if checkpoint is not None:
                checkpoint()
            phase.commit = CommitObservation.UNKNOWN
            if checkpoint is not None:
                publish_summary(run.output, phase.summary, checkpoint=checkpoint)
            else:
                publish_summary(run.output, phase.summary)
            phase.commit = CommitObservation.COMMITTED
        return _summary_result(
            phase.record, phase.summary, phase.commit, initial=phase.initial, write=phase.write
        )
    except (OSError, OdfA11yError, KeyboardInterrupt) as error:
        return _stopped_summary(run, phase, error)


def _stopped_summary(
    run: _Execution, phase: _SummaryPhase, error: KeyboardInterrupt | OSError | OdfA11yError
) -> BatchRecord:
    if phase.commit is CommitObservation.UNKNOWN:
        if isinstance(error, CommittedOutputFailure | PublicationInterruption):
            phase.commit = CommitObservation.COMMITTED
        elif isinstance(error, Cancelled) or not isinstance(error, KeyboardInterrupt):
            phase.commit = CommitObservation.UNPUBLISHED
    return _summary_result(
        phase.record,
        phase.summary,
        phase.commit,
        initial=phase.initial,
        write=phase.write,
        stop=_observe_stop(error, run.output, checkpoint=run.budget.checkpoint),
    )


def _summary_result(
    record: BatchRecord,
    summary: BatchSummary | None,
    commit: CommitObservation,
    *,
    initial: bool,
    write: bool,
    stop: _BatchStop | None = None,
) -> BatchRecord:
    # A successful initial write is interim. Retain its snapshot when a
    # post-commit failure stops execution before any final write.
    expose = (commit is CommitObservation.COMMITTED and (not initial or stop is not None)) or (
        not write and stop is None
    )
    pending = write and stop is not None and commit is CommitObservation.NOT_REQUESTED
    return replace(
        record,
        summary_failure=stop.failure if stop else None,
        _summary=summary if expose else None,
        _summary_pending=record._summary_pending or pending,
        _blocked=record._blocked or bool(stop and stop.blocked),
        _interrupted=record._interrupted or bool(stop and stop.interrupted),
        _initial_summary_commit=commit if initial else record._initial_summary_commit,
        _summary_commit=CommitObservation.NOT_REQUESTED if initial else commit,
    )


def _observe_stop(
    error: KeyboardInterrupt | OSError | OdfA11yError,
    output: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> _BatchStop:
    if isinstance(error, Cancelled):
        failure = RecordedFailure.observe(error.as_record())
    elif isinstance(error, KeyboardInterrupt):
        failure = RecordedFailure(
            "batch-interrupted",
            "The batch was interrupted.",
            OutcomeKind.EXECUTION_FAILURE,
        )
    else:
        diagnostic = IoFailure.from_oserror(error) if isinstance(error, OSError) else error
        failure = _redact_failure(
            diagnostic.as_record(), Redactor.for_locations({"output": output})
        )
    interrupted = isinstance(error, KeyboardInterrupt | BudgetExceeded)
    if checkpoint is not None and not isinstance(error, KeyboardInterrupt):
        try:
            checkpoint()
        except Cancelled as stop:
            interrupted = True
            failure = replace(failure, problems=(*failure.problems, stop.as_record().message))
    return _BatchStop(failure, interrupted, blocked=isinstance(error, OutputOccupied))


def _project_remaining(
    run: _Execution,
    identity: str,
    items: tuple[PreparedItem, ...],
    *,
    check_deadline: bool = False,
) -> _CheckpointScan:
    """Observe every independent item without advancing its journal."""
    results = []
    try:
        for item in items:
            if check_deadline:
                run.budget.check_time()
            binding = digest_of({"batch": identity, "id": item.item.id})
            results.append(
                _measure_checkpoint(
                    run, item, binding, checkpoint=run.budget.checkpoint if check_deadline else None
                )
            )
        return _CheckpointScan(tuple(results), _scan_blocker(results))
    except (KeyboardInterrupt, BudgetExceeded) as error:
        unmeasured = tuple(pending.item.id for pending in items[len(results) :])
        return _CheckpointScan(tuple(results), _scan_blocker(results), error, unmeasured)


def _measure_checkpoint(
    run: _Execution,
    item: PreparedItem,
    binding: str,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> _ItemCheckpoint:
    try:
        return _project_item(run, item, binding, checkpoint=checkpoint)
    except BudgetExceeded:
        raise
    except (OSError, OdfA11yError) as error:
        # A conflicting destination provides no completion evidence.
        failure = _checkpoint_failure(error, run.output)
        return _ItemCheckpoint(BatchItemResult(item.item.id, _checkpoint_failure=failure))


def _scan_blocker(items: list[_ItemCheckpoint]) -> RecordedFailure | None:
    first = None
    for checkpoint in items:
        if (failure := checkpoint.result._checkpoint_failure) is not None:
            if failure.code == "output-occupied":
                return failure
            if first is None:
                first = failure
    return first


def _project_item(
    run: _Execution,
    item: PreparedItem,
    binding: str,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> _ItemCheckpoint:
    id_ = item.item.id
    target = run.output / id_
    started = run.journal / (id_ + ".started.json")
    workspace = run.journal / (id_ + ".work")
    entry = read_terminal(run.journal / (id_ + ".terminal.json"), binding)
    if entry is not None:
        evidence = _verify_terminal(target, item, binding, entry, checkpoint=checkpoint)
        observed = _final_item(run, id_, workspace, binding, entry)
        retirement = JournalWork.RETIRE if workspace.exists() else None
        return _ItemCheckpoint(observed, entry, evidence, journal_work=retirement)
    if not (started.exists() or started.is_symlink()):
        _check_unstarted(target, workspace)
        return _ItemCheckpoint(BatchItemResult(id_))
    _check_start(started, binding)
    promotion = _observe_promotion(item, binding, target, workspace, checkpoint=checkpoint)
    if promotion is None or promotion.directory != target:
        return _ItemCheckpoint(
            BatchItemResult(id_, _started=True, _interrupted=True), promotion=promotion
        )
    observed = _final_item(run, id_, workspace, binding, promotion.completed, require_receipt=True)
    return _ItemCheckpoint(observed, promotion=promotion, journal_work=JournalWork.TERMINAL)


def _final_item(
    run: _Execution,
    item_id: str,
    workspace: Path,
    binding: str,
    result: CompletedRun | RecordedFailure,
    *,
    require_receipt: bool = False,
) -> BatchItemResult:
    observation = BatchItemResult(item_id, result, _started=True)
    try:
        if not _check_retirement(workspace, binding, result) and require_receipt:
            message = "A promoted batch item is missing its promotion receipt."
            raise OutputOccupied(message)
    except (OSError, OdfA11yError) as error:
        return replace(observation, _checkpoint_failure=_checkpoint_failure(error, run.output))
    return observation


def _checkpoint_failure(error: OSError | OdfA11yError, output: Path) -> RecordedFailure:
    return replace(_observe_stop(error, output).failure, remedy=None)


def _process_item(
    run: _Execution,
    item: PreparedItem,
    checkpoint: _ItemCheckpoint,
    binding: str,
    observer: ProgressObserver | None,
) -> RunRecord | CompletedRun | RecordedFailure:
    id_ = item.item.id
    target = run.output / id_
    record = run.journal / (id_ + ".terminal.json")
    started = run.journal / (id_ + ".started.json")
    workspace = run.journal / (id_ + ".work")
    if (finished := checkpoint.terminal) is not None:
        if read_terminal(record, binding) != finished:
            message = "The batch terminal record changed after reconciliation."
            raise OutputOccupied(message)
        if checkpoint.terminal_evidence is not None and not checkpoint.terminal_evidence.unchanged(
            target
        ):
            _verify_terminal(target, item, binding, finished)
        _retire_workspace(workspace, binding, finished)
        return finished
    if started.exists() or started.is_symlink():
        recovered = _recover(
            run,
            item,
            binding,
            target,
            started=started,
            workspace=workspace,
            prior=checkpoint.promotion,
        )
        if recovered is not None:
            run.budget.check_cancellation()
            terminal(record, binding, recovered)
            run.budget.check_cancellation()
            _retire_workspace(workspace, binding, recovered)
            return recovered
    else:
        _check_unstarted(target, workspace)
        write_json(started, {"binding": binding})
    result = _run_item(
        item,
        workspace,
        target,
        binding,
        observer=observer,
        runner=run.runner,
        checkpoint=run.budget.checkpoint,
    )
    if isinstance(result, RecordedFailure):
        terminal(record, binding, result)
        return result
    completed_run, receipt = result
    run.budget.check_cancellation()
    terminal(record, binding, receipt)
    run.budget.check_cancellation()
    _retire_workspace(workspace, binding, receipt)
    return completed_run


def _check_unstarted(target: Path, workspace: Path) -> None:
    if target.exists() or target.is_symlink() or workspace.exists() or workspace.is_symlink():
        message = "A batch item location is occupied without a journaled start."
        raise OutputOccupied(message)


def _recover(
    run: _Execution,
    item: PreparedItem,
    binding: str,
    target: Path,
    *,
    started: Path,
    workspace: Path,
    prior: _Promotion | None,
) -> CompletedRun | None:
    _check_start(started, binding)
    observation = _refresh_promotion(item, binding, target, workspace, prior)
    if observation is None:
        if workspace.exists():
            shutil.rmtree(workspace)
        return None
    if prior is None:
        run.budget.retain(observation.evidence.byte_count)
    if observation.directory != target:
        if observation.receipt is None:
            terminal(workspace / "receipt.json", binding, observation.completed)
        run.budget.check_cancellation()
        _promote_item(
            observation.directory,
            target,
            item,
            binding,
            observation.completed,
            checkpoint=run.budget.checkpoint,
        )
    elif not _check_retirement(workspace, binding, observation.completed):
        message = "A promoted batch item is missing its promotion receipt."
        raise OutputOccupied(message)
    return observation.completed


def _refresh_promotion(
    item: PreparedItem, binding: str, target: Path, workspace: Path, prior: _Promotion | None
) -> _Promotion | None:
    if prior is not None:
        sibling = workspace / "bundle" if prior.directory == target else target
        if (
            not (sibling.exists() or sibling.is_symlink())
            and _read_receipt(workspace, binding) == prior.receipt
            and prior.evidence.unchanged(prior.directory)
        ):
            return prior
    observation = _observe_promotion(item, binding, target, workspace)
    if prior is not None and (observation is None or observation.completed != prior.completed):
        message = "Previously verified staged or promoted evidence changed."
        raise OutputOccupied(message)
    return observation


def _promote_item(
    staged: Path,
    target: Path,
    item: PreparedItem,
    binding: str,
    receipt: CompletedRun,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> None:
    try:
        if checkpoint is not None:
            publish_directory(staged, target, exclusive=True, checkpoint=checkpoint)
        else:
            publish_directory(staged, target, exclusive=True)
    except CommittedOutputFailure:
        raise
    except OutputOccupied, IoFailure:
        if staged.exists() or staged.is_symlink() or not (target.exists() or target.is_symlink()):
            raise
        # A concurrent promotion may have moved our exact staging directory.
        _verified_promotion(target, item, binding, receipt, require_receipt=True)


def _read_receipt(workspace: Path, binding: str) -> CompletedRun | None:
    if workspace.is_symlink() or (workspace.exists() and not workspace.is_dir()):
        message = "The interrupted item workspace is unsafe."
        raise OutputOccupied(message)
    receipt = read_terminal(workspace / "receipt.json", binding)
    if isinstance(receipt, RecordedFailure):
        message = "A batch promotion receipt must identify sealed evidence."
        raise OutputOccupied(message)
    return receipt


def _observe_promotion(
    item: PreparedItem,
    binding: str,
    target: Path,
    workspace: Path,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> _Promotion | None:
    """Verify a promotion checkpoint without creating a receipt or moving evidence."""
    receipt = _read_receipt(workspace, binding)
    sealed = workspace / "bundle"
    moved = target.exists() or target.is_symlink()
    staged = sealed.exists() or sealed.is_symlink()
    if moved and staged:
        message = "Both staged and final batch evidence are occupied."
        raise OutputOccupied(message)
    if not (moved or staged):
        if receipt is not None:
            message = "The batch receipt has no matching sealed evidence."
            raise OutputOccupied(message)
        return None
    directory = target if moved else sealed
    evidence = _verified_promotion(
        directory, item, binding, receipt, require_receipt=moved, checkpoint=checkpoint
    )
    return _Promotion(directory, evidence, receipt)


def _verified_promotion(
    directory: Path,
    item: PreparedItem,
    binding: str,
    receipt: CompletedRun | None,
    *,
    require_receipt: bool,
    checkpoint: Callable[[], None] | None = None,
) -> VerifiedEvidence:
    if require_receipt and receipt is None:
        message = "A promoted batch item is missing its promotion receipt."
        raise OutputOccupied(message)
    evidence = (
        _verified(directory, item, binding, checkpoint=checkpoint)
        if checkpoint is not None
        else _verified(directory, item, binding)
    )
    if receipt is not None and receipt != evidence.completed:
        message = "The sealed item differs from its batch promotion receipt."
        raise OutputOccupied(message)
    return evidence


def _check_retirement(
    workspace: Path, binding: str, finished: CompletedRun | RecordedFailure
) -> bool:
    """Check that the only retained workspace artifact is the matching receipt."""
    receipt = _read_receipt(workspace, binding)
    if not workspace.exists():
        return False
    contents = {path.name for path in workspace.iterdir()}
    if contents and (receipt != finished or contents != {"receipt.json"}):
        message = "The batch workspace differs from its terminal journal record."
        raise OutputOccupied(message)
    return bool(contents)


def _retire_workspace(
    workspace: Path, binding: str, finished: CompletedRun | RecordedFailure
) -> None:
    if _check_retirement(workspace, binding, finished):
        (workspace / "receipt.json").unlink()
    if workspace.exists():
        workspace.rmdir()


def _check_start(started: Path, binding: str) -> None:
    try:
        previous, _ = read_evidence_json(started, MAX_JOURNAL_RECORD)
    except (OSError, ValueError, RecursionError, PackageError) as error:
        message = "An interrupted item has an unreadable journal identity."
        raise OutputOccupied(message) from error
    if previous != {"binding": binding}:
        message = "An interrupted item has the wrong journal identity."
        raise OutputOccupied(message)


def _verified(
    target: Path,
    item: PreparedItem,
    binding: str,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> VerifiedEvidence:
    return verified_run(
        target,
        binding=binding,
        source_sha256=item.source.digest if item.source else None,
        checkpoint=checkpoint,
    )


def _verify_terminal(
    target: Path,
    item: PreparedItem,
    binding: str,
    finished: CompletedRun | RecordedFailure,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> VerifiedEvidence | None:
    if isinstance(finished, CompletedRun):
        verified = (
            _verified(target, item, binding, checkpoint=checkpoint)
            if checkpoint is not None
            else _verified(target, item, binding)
        )
        if verified.completed != finished:
            message = "A completed batch bundle differs from its terminal journal record."
            raise OutputOccupied(message)
        return verified
    if target.exists() or target.is_symlink():
        message = "A terminally refused batch item has an occupied output."
        raise OutputOccupied(message)
    return None


def _run_item(
    prepared: PreparedItem,
    workspace: Path,
    target: Path,
    binding: str,
    *,
    observer: ProgressObserver | None,
    runner: ItemRunner,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[RunRecord, CompletedRun] | RecordedFailure:
    if prepared.refusal is not None:
        return prepared.refusal
    if prepared.source is None or prepared.plan is None:
        message = "Prepared batch item has no captured input."
        raise RuntimeError(message)
    workspace.mkdir()
    staged = workspace / "bundle"
    receipt_path = workspace / "receipt.json"
    try:
        try:
            result = runner(
                prepared.source,
                prepared.plan.path,
                staged,
                binding,
                observer,
                prepared.item.options,
            )
        except KeyboardInterrupt, BudgetExceeded:
            raise
        except (OSError, OdfA11yError) as error:
            if staged.exists() or staged.is_symlink():
                raise
            return _failure(prepared.item, target, error)
        if checkpoint is not None:
            checkpoint()
        receipt = _verified(staged, prepared, binding).completed
        terminal(receipt_path, binding, receipt)
        if checkpoint is not None:
            checkpoint()
        _promote_item(staged, target, prepared, binding, receipt, checkpoint=checkpoint)
        return result, receipt
    finally:
        if not (staged.exists() or staged.is_symlink() or receipt_path.exists()):
            shutil.rmtree(workspace)


def _failure(item: BatchItem, target: Path, exc: OSError | OdfA11yError) -> RecordedFailure:
    error = IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
    redactor = Redactor.for_locations({
        "source": item.source,
        "plan": item.plan,
        "inputs": item.source.parent,
        "output": target,
    })
    return _redact_failure(error.as_record(), redactor)


def _redact_failure(failure: Failure, redactor: Redactor) -> RecordedFailure:
    remedy = failure.remedy
    if remedy is not None:
        remedy = replace(
            remedy,
            target=redactor.text(remedy.target) if remedy.target else None,
            detail=redactor.text(remedy.detail) if remedy.detail else None,
        )
    return RecordedFailure.observe(
        replace(
            failure,
            remedy=remedy,
            message=redactor.text(failure.message),
            details=redactor.text(failure.details),
            problems=tuple(redactor.text(problem) for problem in failure.problems),
        )
    )
