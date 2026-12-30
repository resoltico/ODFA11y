# SPDX-License-Identifier: AGPL-3.0-only
"""Capture one batch identity and reconcile each independent durable outcome."""

import shutil
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path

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
from odfa11y.errors import Failure, IoFailure, OdfA11yError, OutputOccupied, PackageError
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


def execute(
    batch_file: str | Path,
    output_dir: str | Path,
    *,
    on_progress: ProgressObserver | None = None,
    runner: ItemRunner,
    profile: Profile,
    warning_policy: WarningPolicy,
    options: Callable[[], JsonObject],
    resume: bool = False,
    budget: Budget,
) -> BatchRecord:
    """Retain completed runs and preparation refusals through failure or interruption."""
    batch_file, output = Path(batch_file), Path(output_dir)
    with ExitStack() as lifetime:
        captured = lifetime.enter_context(
            capture_source(batch_file, limit=MAX_BATCH_BYTES, checkpoint=budget.check_time)
        )
        items = load_batch_file(captured.path, base=batch_file.parent)
        preflight(batch_file, output, items, resume=resume)
        budget.check_time()
        journal = _journal(output, resume=True) if resume else None
        previous = None
        if journal is not None:
            _own(lifetime, journal)
            previous = _read_identity(journal)
        prepared = _capture(items, output, lifetime, budget)
        shape: JsonObject = {
            "contract": JOURNAL_CONTRACT,
            "manifest": captured.digest,
            "options": options(),
            "items": [item.identity() for item in prepared],
        }
        budget.check_time()
        if journal is None:
            journal = _journal(output, resume=False)
            _own(lifetime, journal)
        if previous is None:
            write_json(journal / "batch.json", shape)
        elif previous != shape:
            message = (
                "Batch bytes, options or execution context changed. Restore the original "
                "inputs, tools and locale or choose a fresh batch output."
            )
            raise OutputOccupied(message)
        return _execute_items(
            _Execution(output, journal, shape, runner, on_progress, budget),
            prepared,
            BatchRecord(profile, warning_policy=warning_policy),
            resume=resume,
        )


def _own(lifetime: ExitStack, journal: Path) -> None:
    try:
        lifetime.enter_context(FileLock(journal / "owner.lock", timeout=0, mode=0o600))
    except LockTimeout as error:
        message = "Another invocation owns this batch journal."
        raise OutputOccupied(message) from error


def _journal(output: Path, *, resume: bool) -> Path:
    journal = output / ".journal"
    if resume:
        if journal.is_symlink() or not journal.is_dir():
            message = "No current batch journal exists at the requested resume output."
            raise OutputOccupied(message)
    else:
        try:
            output.mkdir(parents=True)
        except FileExistsError as error:
            message = "Another invocation occupied the requested batch output."
            raise OutputOccupied(message) from error
        journal.mkdir()
    return journal


def _capture(
    items: tuple[BatchItem, ...], output: Path, lifetime: ExitStack, budget: Budget
) -> tuple[PreparedItem, ...]:
    remaining = MAX_CAPTURE_BYTES
    prepared = []
    for item in items:
        source = plan = None
        try:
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


def _execute_items(
    run: _Execution,
    prepared: tuple[PreparedItem, ...],
    record: BatchRecord,
    *,
    resume: bool,
) -> BatchRecord:
    identity = digest_of(run.shape)
    completed = []
    if not resume:
        initial = _publish_summary(
            replace(record, items=tuple(BatchItemResult(item.item.id) for item in prepared)),
            run.output,
        )
        record = replace(record, _initial_summary_commit=initial._summary_commit)
        if initial.summary_failure is not None:
            return replace(
                initial,
                _initial_summary_commit=initial._summary_commit,
                _summary_commit=CommitObservation.NOT_REQUESTED,
            )
    notify = run.observer
    try:
        for item in prepared:
            run.budget.check_time()
            id_ = item.item.id
            with step(notify, Step.BATCH_ITEM, item=id_) as progress:
                observer = (
                    (lambda event, identity=id_: notify(replace(event, item=identity)))
                    if notify
                    else None
                )
                result = _process_item(
                    run, item, digest_of({"batch": identity, "id": id_}), observer
                )
                completed.append(BatchItemResult(id_, result, _started=True))
                if isinstance(result, RecordedFailure):
                    progress.state = StepState.FAILED
    except (KeyboardInterrupt, BudgetExceeded, IoFailure, OSError) as error:
        remaining = _project_remaining(run, identity, prepared[len(completed) :])
        result = replace(
            record,
            items=(*completed, *remaining),
            failure=_stop_failure(error, run.output),
            _interrupted=isinstance(error, KeyboardInterrupt | BudgetExceeded),
        )
    else:
        result = replace(record, items=tuple(completed), _complete=True)
    return _publish_summary(result, run.output)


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
) -> tuple[BatchItemResult, ...]:
    """Recover durable outcomes without consuming the stopped invocation's budget."""
    results = []
    for item in items:
        id_ = item.item.id
        binding = digest_of({"batch": identity, "id": id_})
        target = run.output / id_
        started = run.journal / (id_ + ".started.json")
        entry = read_terminal(run.journal / (id_ + ".terminal.json"), binding)
        if entry is not None:
            _verify_terminal(target, item, binding, entry)
            results.append(BatchItemResult(id_, entry, _started=True))
        elif started.exists() or started.is_symlink():
            _check_start(started, binding)
            if target.exists() or target.is_symlink():
                receipt = _read_receipt(run.journal / (id_ + ".work"), binding)
                completed = _verified_promotion(
                    target, item, binding, receipt, require_receipt=True
                )
                results.append(BatchItemResult(id_, completed, _started=True))
            else:
                results.append(BatchItemResult(id_, _started=True, _interrupted=True))
        else:
            results.append(BatchItemResult(id_))
    return tuple(results)


def _process_item(
    run: _Execution,
    item: PreparedItem,
    binding: str,
    observer: ProgressObserver | None,
) -> RunRecord | CompletedRun | RecordedFailure:
    id_ = item.item.id
    target = run.output / id_
    record = run.journal / (id_ + ".terminal.json")
    started = run.journal / (id_ + ".started.json")
    workspace = run.journal / (id_ + ".work")
    finished = read_terminal(record, binding)
    if finished is not None:
        _verify_terminal(target, item, binding, finished)
        _retire_workspace(workspace, binding, finished)
        if isinstance(finished, CompletedRun):
            _retain_existing(target, run.budget)
        return finished
    if started.exists() or started.is_symlink():
        recovered = _recover(run, item, binding, target, started=started, workspace=workspace)
        if recovered is not None:
            terminal(record, binding, recovered)
            _retire_workspace(workspace, binding, recovered)
            return recovered
    else:
        if target.exists() or target.is_symlink() or workspace.exists() or workspace.is_symlink():
            message = "A batch item location is occupied without a journaled start."
            raise OutputOccupied(message)
        write_json(started, {"binding": binding})
    result = _run_item(item, workspace, target, binding, observer=observer, runner=run.runner)
    if isinstance(result, RecordedFailure):
        terminal(record, binding, result)
        return result
    completed_run, receipt = result
    terminal(record, binding, receipt)
    _retire_workspace(workspace, binding, receipt)
    return completed_run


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
        if workspace.exists():
            shutil.rmtree(workspace)
        return None
    directory = target if moved else sealed
    completed = _verified_promotion(directory, item, binding, receipt, require_receipt=moved)
    _retain_existing(directory, run.budget)
    if staged:
        if receipt is None:
            terminal(workspace / "receipt.json", binding, completed)
        publish_directory(sealed, target)
    return completed


def _read_receipt(workspace: Path, binding: str) -> CompletedRun | None:
    if workspace.is_symlink() or (workspace.exists() and not workspace.is_dir()):
        message = "The interrupted item workspace is unsafe."
        raise OutputOccupied(message)
    receipt = read_terminal(workspace / "receipt.json", binding)
    if isinstance(receipt, RecordedFailure):
        message = "A batch promotion receipt must identify sealed evidence."
        raise OutputOccupied(message)
    return receipt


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


def _retire_workspace(
    workspace: Path, binding: str, finished: CompletedRun | RecordedFailure
) -> None:
    receipt = _read_receipt(workspace, binding)
    if not workspace.exists():
        return
    contents = {path.name for path in workspace.iterdir()}
    if contents:
        if receipt != finished or contents != {"receipt.json"}:
            message = "The batch workspace differs from its terminal journal record."
            raise OutputOccupied(message)
        (workspace / "receipt.json").unlink()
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
        publish_directory(staged, target)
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
