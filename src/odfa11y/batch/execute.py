# SPDX-License-Identifier: AGPL-3.0-only
"""Capture one batch identity and reconcile each independent durable outcome."""

import shutil
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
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
    digest_of,
    read_terminal,
    terminal,
    verified_run,
    write_json,
)
from odfa11y.batch.record import BatchItemResult, BatchRecord
from odfa11y.budget import Budget, BudgetExceeded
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


@dataclass(frozen=True, slots=True)
class _Promotion:
    directory: Path
    completed: CompletedRun
    receipt: CompletedRun | None


@dataclass(frozen=True, slots=True)
class _ItemCheckpoint:
    result: BatchItemResult
    terminal: CompletedRun | RecordedFailure | None = None
    promoted: CompletedRun | None = None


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
        return _after_batch_cleanup(result, output, error)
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
                publish_directory(staged, run.output, exclusive=True)
            except CommittedOutputFailure, PublicationInterruption:
                commit = CommitObservation.COMMITTED
                raise
            commit = CommitObservation.COMMITTED
        # Acquire the journal lock after rename. A resume that wins this
        # gap owns the checkpoint, including when startup stops here.
        _own(lifetime, run.journal)
        _require_identity(run.shape, _read_identity(run.journal))
    except (OSError, OdfA11yError, KeyboardInterrupt) as error:
        if isinstance(error, OutputOccupied) and commit is CommitObservation.UNPUBLISHED:
            remedy = Remedy(RemedyAction.CHOOSE_BATCH_ROOT, run.output.name)
            raise OutputOccupied(error.message, remedy=remedy) from error
        return replace(
            record,
            failure=_stop_failure(error, run.output),
            _interrupted=isinstance(error, KeyboardInterrupt | BudgetExceeded),
            _root_commit=commit,
            _blocked=isinstance(error, OutputOccupied),
            _summary_commit=CommitObservation.NOT_REQUESTED,
        )
    return replace(record, _root_commit=commit)


def _after_batch_cleanup(
    result: BatchRecord, output: Path, error: OSError | OdfA11yError | KeyboardInterrupt
) -> BatchRecord:
    observed = _stop_failure(error, output)
    if result.failure is None:
        failure = replace(observed, message=f"Batch cleanup failed. {observed.message}")
    else:
        failure = replace(
            result.failure,
            problems=(*result.failure.problems, f"Batch cleanup failed. {observed.message}"),
        )
    return replace(
        result, failure=failure, _blocked=result._blocked or isinstance(error, OutputOccupied)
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
    identity = digest_of(run.shape)
    completed = []
    checkpoints = None
    in_flight = None
    notify = run.observer
    try:
        checkpoints, blocker = _project_remaining(run, identity, prepared)
        if blocker is not None:
            return _blocked_batch(record, tuple(item.result for item in checkpoints), blocker)
        if not resume and _untouched(run):
            initial = _publish_summary(record, run.output)
            record = replace(record, _initial_summary_commit=initial._summary_commit)
            if initial.summary_failure is not None:
                return replace(
                    initial,
                    _initial_summary_commit=initial._summary_commit,
                    _summary_commit=CommitObservation.NOT_REQUESTED,
                )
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
                result = _process_item(run, item, checkpoint, binding, observer)
                completed.append(BatchItemResult(id_, result, _started=True))
                if isinstance(result, RecordedFailure):
                    progress.state = StepState.FAILED
    except (KeyboardInterrupt, OdfA11yError, OSError) as error:
        offset = len(completed)
        remaining, conflict = _after_stop(
            run,
            identity,
            prepared[offset:],
            checkpoints[offset:] if checkpoints is not None else None,
            refresh=in_flight == offset,
        )
        failure = _stop_failure(error, run.output)
        interrupted = isinstance(error, KeyboardInterrupt | BudgetExceeded)
        if conflict is not None and conflict != failure:
            strongest = (
                failure.outcome_kind
                if failure.outcome_kind is OutcomeKind.EXECUTION_FAILURE
                else conflict.outcome_kind
            )
            failure = replace(
                conflict, outcome_kind=strongest, problems=(*conflict.problems, failure.message)
            )
        observed = (*completed, *(checkpoint.result for checkpoint in remaining))
        if conflict is not None or isinstance(error, OutputOccupied):
            return _blocked_batch(replace(record, _interrupted=interrupted), observed, failure)
        result = replace(
            record,
            items=observed,
            failure=failure,
            _interrupted=interrupted,
        )
    else:
        result = replace(record, items=tuple(completed), _complete=True)
    return _publish_summary(result, run.output)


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
) -> tuple[tuple[_ItemCheckpoint, ...], RecordedFailure | None]:
    if prior is None:
        return _project_remaining(run, identity, pending)
    if not refresh:
        return prior, None
    # Only the in-flight item can have advanced since the matched scan.
    current, conflict = _project_remaining(run, identity, pending[:1])
    return (*current, *prior[1:]), conflict


def _untouched(run: _Execution) -> bool:
    """Whether startup still owns the first summary checkpoint."""
    # A concurrent resume may finish items before the publisher acquires
    # the lock. Preserve those results and any existing summary.
    return not (run.output / "batch.json").exists() and all(
        entry.name in {"batch.json", "owner.lock"} for entry in run.journal.iterdir()
    )


def _publish_summary(record: BatchRecord, output: Path) -> BatchRecord:
    try:
        record.publish(output)
    except (CommittedOutputFailure, PublicationInterruption) as error:
        return replace(
            record,
            summary_failure=_stop_failure(error, output),
            _summary_commit=CommitObservation.COMMITTED,
        )
    except KeyboardInterrupt as error:
        return replace(
            record,
            summary_failure=_stop_failure(error, output),
            _summary_commit=CommitObservation.UNKNOWN,
        )
    except (OSError, OdfA11yError) as error:
        return replace(
            record,
            summary_failure=_stop_failure(error, output),
            _blocked=isinstance(error, OutputOccupied),
            _summary_commit=CommitObservation.UNPUBLISHED,
        )
    return replace(record, _summary_commit=CommitObservation.COMMITTED)


def _stop_failure(
    error: KeyboardInterrupt | OSError | OdfA11yError, output: Path
) -> RecordedFailure:
    if isinstance(error, KeyboardInterrupt):
        return RecordedFailure(
            "batch-interrupted",
            "The batch was interrupted. Verify recorded evidence before resuming.",
            OutcomeKind.EXECUTION_FAILURE,
        )
    failure = IoFailure.from_oserror(error) if isinstance(error, OSError) else error
    return _redact_failure(failure.as_record(), Redactor.for_locations({"output": output}))


def _project_remaining(
    run: _Execution,
    identity: str,
    items: tuple[PreparedItem, ...],
) -> tuple[tuple[_ItemCheckpoint, ...], RecordedFailure | None]:
    """Observe every independent item without advancing its journal."""
    results = []
    conflict = None
    for item in items:
        id_ = item.item.id
        binding = digest_of({"batch": identity, "id": id_})
        try:
            observed = _project_item(run, item, binding)
        except (OSError, OdfA11yError) as error:
            # A conflicting destination provides no completion evidence.
            failure = _checkpoint_failure(error, run.output)
            observed = _ItemCheckpoint(BatchItemResult(id_, _checkpoint_failure=failure))
        if (failure := observed.result._checkpoint_failure) is not None and (
            conflict is None
            or (conflict.code != "output-occupied" and failure.code == "output-occupied")
        ):
            conflict = failure
        results.append(observed)
    return tuple(results), conflict


def _project_item(run: _Execution, item: PreparedItem, binding: str) -> _ItemCheckpoint:
    id_ = item.item.id
    target = run.output / id_
    started = run.journal / (id_ + ".started.json")
    workspace = run.journal / (id_ + ".work")
    entry = read_terminal(run.journal / (id_ + ".terminal.json"), binding)
    if entry is not None:
        _verify_terminal(target, item, binding, entry)
        observed = _final_item(run, id_, workspace, binding, entry)
        return _ItemCheckpoint(observed, entry)
    if not (started.exists() or started.is_symlink()):
        _check_unstarted(target, workspace)
        return _ItemCheckpoint(BatchItemResult(id_))
    _check_start(started, binding)
    promotion = _observe_promotion(item, binding, target, workspace)
    if promotion is None or promotion.directory != target:
        return _ItemCheckpoint(BatchItemResult(id_, _started=True, _interrupted=True))
    observed = _final_item(run, id_, workspace, binding, promotion.completed, require_receipt=True)
    return _ItemCheckpoint(observed, promoted=promotion.completed)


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
    return replace(_stop_failure(error, output), remedy=None)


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
        _retire_workspace(workspace, binding, finished)
        if isinstance(finished, CompletedRun):
            _retain_existing(target, run.budget)
        return finished
    if (promoted := checkpoint.promoted) is not None:
        if not _check_retirement(workspace, binding, promoted):
            message = "A promoted batch item is missing its promotion receipt."
            raise OutputOccupied(message)
        _retain_existing(target, run.budget)
        terminal(record, binding, promoted)
        _retire_workspace(workspace, binding, promoted)
        return promoted
    if started.exists() or started.is_symlink():
        recovered = _recover(run, item, binding, target, started=started, workspace=workspace)
        if recovered is not None:
            terminal(record, binding, recovered)
            _retire_workspace(workspace, binding, recovered)
            return recovered
    else:
        _check_unstarted(target, workspace)
        write_json(started, {"binding": binding})
    result = _run_item(item, workspace, target, binding, observer=observer, runner=run.runner)
    if isinstance(result, RecordedFailure):
        terminal(record, binding, result)
        return result
    completed_run, receipt = result
    terminal(record, binding, receipt)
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
) -> CompletedRun | None:
    _check_start(started, binding)
    observation = _observe_promotion(item, binding, target, workspace)
    if observation is None:
        if workspace.exists():
            shutil.rmtree(workspace)
        return None
    _retain_existing(observation.directory, run.budget)
    if observation.directory != target:
        if observation.receipt is None:
            terminal(workspace / "receipt.json", binding, observation.completed)
        _promote_item(observation.directory, target, item, binding, observation.completed)
    return observation.completed


def _promote_item(
    staged: Path, target: Path, item: PreparedItem, binding: str, receipt: CompletedRun
) -> None:
    try:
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
    item: PreparedItem, binding: str, target: Path, workspace: Path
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
    completed = _verified_promotion(directory, item, binding, receipt, require_receipt=moved)
    return _Promotion(directory, completed, receipt)


def _verified_promotion(
    directory: Path,
    item: PreparedItem,
    binding: str,
    receipt: CompletedRun | None,
    *,
    require_receipt: bool,
) -> CompletedRun:
    if require_receipt and receipt is None:
        message = "A promoted batch item is missing its promotion receipt."
        raise OutputOccupied(message)
    completed = _verified(directory, item, binding)
    if receipt is not None and receipt != completed:
        message = "The sealed item differs from its batch promotion receipt."
        raise OutputOccupied(message)
    return completed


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


def _retain_existing(directory: Path, budget: Budget) -> None:
    budget.retain(sum(path.stat().st_size for path in directory.rglob("*") if path.is_file()))


def _verified(target: Path, item: PreparedItem, binding: str) -> CompletedRun:
    return verified_run(
        target, binding=binding, source_sha256=item.source.digest if item.source else None
    )


def _verify_terminal(
    target: Path,
    item: PreparedItem,
    binding: str,
    finished: CompletedRun | RecordedFailure,
) -> None:
    if isinstance(finished, CompletedRun):
        if _verified(target, item, binding) != finished:
            message = "A completed batch bundle differs from its terminal journal record."
            raise OutputOccupied(message)
    elif target.exists() or target.is_symlink():
        message = "A terminally refused batch item has an occupied output."
        raise OutputOccupied(message)


def _run_item(
    prepared: PreparedItem,
    workspace: Path,
    target: Path,
    binding: str,
    *,
    observer: ProgressObserver | None,
    runner: ItemRunner,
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
        receipt = _verified(staged, prepared, binding)
        terminal(receipt_path, binding, receipt)
        _promote_item(staged, target, prepared, binding, receipt)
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
