# SPDX-License-Identifier: AGPL-3.0-only
"""Immutable batch snapshots derive acceptance from runs and preparation failures."""

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Literal

from odfa11y.batch.journal import CompletedRun
from odfa11y.contracts import JsonProperty, Pattern, record_dict
from odfa11y.errors import RemedyAction
from odfa11y.evidence.failure import RecordedFailure, RecordedRemedy
from odfa11y.run.record import RunRecord, StageResult
from odfa11y.status import CommitObservation, OutcomeKind, Profile, WarningPolicy, combine_statuses
lazy from odfa11y.contracts import JsonObject
lazy from odfa11y.progress import ProgressDeliveryFailure, Stage

BATCH_RESULT_VERSION: Literal[4] = 4

type BatchStatus = Literal["running", "completed", "failed", "interrupted"]
type BatchItemStatus = Literal["pending", "running", "recorded", "refused", "interrupted"]


class JournalWork(StrEnum):
    """Unfinished journal work for a verified item."""

    TERMINAL = "write-terminal"
    RETIRE = "retire-workspace"

    @property
    def meaning(self) -> str:
        return {
            self.TERMINAL: "Published evidence still needs its terminal journal entry.",
            self.RETIRE: "A finalized item still has an authenticated workspace to retire.",
        }[self]


@dataclass(frozen=True, slots=True)
class BatchItemResult:
    """A pending invocation, a completed run or a preparation failure; never a fabricated run."""

    id: str
    _result: RunRecord | CompletedRun | RecordedFailure | None = None
    _started: bool = False
    _interrupted: bool = False
    _checkpoint_failure: RecordedFailure | None = None

    @property
    def stages(self) -> tuple[StageResult, ...]:
        """Expose completed run stages without duplicating them in the batch summary."""
        return self._result.stages if isinstance(self._result, RunRecord) else ()

    @JsonProperty
    def error(self) -> RecordedFailure | None:
        if self._checkpoint_failure is not None:
            return self._checkpoint_failure
        return self._result if isinstance(self._result, RecordedFailure) else None

    @JsonProperty
    def evidence(self) -> str | None:
        return self.id if isinstance(self._result, (RunRecord, CompletedRun)) else None

    @JsonProperty
    def failed_stage(self) -> Stage | None:
        return (
            self._result.failed_stage
            if isinstance(self._result, (RunRecord, CompletedRun))
            else None
        )

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind | None:
        if self._interrupted:
            return OutcomeKind.EXECUTION_FAILURE
        observation = self._result or self._checkpoint_failure
        return observation.outcome_kind if observation is not None else None

    @JsonProperty
    def status(self) -> BatchItemStatus:
        """Describe invocation lifetime, deriving acceptance from its actual result."""
        if self._interrupted:
            return "interrupted"
        if self._result is not None:
            return "refused" if isinstance(self._result, RecordedFailure) else "recorded"
        if self._checkpoint_failure is not None:
            return "refused"
        return "running" if self._started else "pending"


@dataclass(frozen=True, slots=True)
class BatchItemSummary:
    """The item facts retained in the durable summary."""

    id: str
    error: RecordedFailure | None
    evidence: str | None
    failed_stage: Stage | None
    outcome_kind: OutcomeKind | None
    status: BatchItemStatus


@dataclass(frozen=True, slots=True)
class BatchSummary:
    """A durable checkpoint projection bound to the immutable journal identity."""

    journal_sha256: Annotated[str, Pattern(r"^[0-9a-f]{64}$")]
    profile: Profile
    items: tuple[BatchItemSummary, ...]
    warning_policy: WarningPolicy
    failure: RecordedFailure | None
    summary_failure: RecordedFailure | None
    outcome_kind: OutcomeKind
    status: BatchStatus
    pending_ids: tuple[str, ...]
    remaining_ids: tuple[str, ...]
    recovery: RecordedRemedy | None
    schema_version: Literal[4] = field(default=4, init=False)

    def as_dict(self) -> JsonObject:
        return record_dict(self)

    def to_bytes(self) -> bytes:
        return (json.dumps(self.as_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8")


@dataclass(frozen=True, slots=True)
class BatchRecord:
    """The live batch result, including invocation-only observations."""

    profile: Profile
    items: tuple[BatchItemResult, ...] = ()
    _complete: bool = False
    _interrupted: bool = False
    warning_policy: WarningPolicy = WarningPolicy.REVIEW
    failure: RecordedFailure | None = None
    summary_failure: RecordedFailure | None = None
    _progress_failures: tuple[ProgressDeliveryFailure, ...] = ()
    _unmeasured_ids: tuple[str, ...] = field(default=(), compare=False)
    _cleanup_failure: RecordedFailure | None = field(default=None, compare=False)
    _summary: BatchSummary | None = field(default=None, compare=False, repr=False)

    _root_commit: CommitObservation = field(default=CommitObservation.NOT_REQUESTED, compare=False)
    _blocked: bool = field(default=False, compare=False)
    _journal_work: tuple[tuple[str, JournalWork], ...] = field(default=(), compare=False)
    _summary_pending: bool = field(default=False, compare=False)
    _minimum_evidence_bytes: int | None = field(default=None, compare=False)
    _summary_commit: CommitObservation = field(default=CommitObservation.UNKNOWN, compare=False)
    _initial_summary_commit: CommitObservation = field(
        default=CommitObservation.NOT_REQUESTED, compare=False
    )

    @property
    def publications(self) -> dict[str, CommitObservation]:
        """Report the initialized root, item evidence, and each summary write separately."""
        if any(item.evidence is not None for item in self.items):
            items = CommitObservation.COMMITTED
        elif self.unmeasured_ids or any(
            item._checkpoint_failure or item.status == "interrupted" for item in self.items
        ):
            items = CommitObservation.UNKNOWN
        else:
            items = CommitObservation.UNPUBLISHED
        return {
            "batch-root": self._root_commit,
            "batch-items": items,
            "batch-summary": self._summary_commit,
            "batch-initial-summary": self._initial_summary_commit,
        }

    @property
    def progress_failures(self) -> tuple[ProgressDeliveryFailure, ...]:
        return self._progress_failures

    @JsonProperty
    def unmeasured_ids(self) -> tuple[str, ...]:
        """Items whose retained checkpoint was not observed in this invocation."""
        return self._unmeasured_ids

    @JsonProperty
    def cleanup_failure(self) -> RecordedFailure | None:
        """Invocation-local failure after the batch reached an observed result."""
        return self._cleanup_failure

    @property
    def strict(self) -> bool:
        return self.warning_policy.strict

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        item_outcomes = (item.outcome_kind or OutcomeKind.PASSED for item in self.items)
        return combine_statuses((
            *item_outcomes,
            *(
                item._checkpoint_failure.outcome_kind
                for item in self.items
                if item._checkpoint_failure is not None
            ),
            *(
                failure.outcome_kind
                for failure in (self.failure, self.summary_failure, self.cleanup_failure)
                if failure
            ),
        ))

    @JsonProperty
    def status(self) -> BatchStatus:
        if self._interrupted:
            return "interrupted"
        if self.failure or self.summary_failure or self.cleanup_failure or self._complete:
            return "failed" if self.outcome_kind else "completed"
        return "running"

    @JsonProperty
    def schema_version(self) -> Literal[4]:
        return BATCH_RESULT_VERSION

    @JsonProperty
    def pending_ids(self) -> tuple[str, ...]:
        return tuple(
            item.id for item in self.items if not item._started and item._checkpoint_failure is None
        )

    @JsonProperty
    def remaining_ids(self) -> tuple[str, ...]:
        return tuple(
            item.id for item in self.items if item.status in {"pending", "running", "interrupted"}
        )

    @JsonProperty
    def recovery(self) -> RecordedRemedy | None:
        if self._root_commit is not CommitObservation.COMMITTED or self._blocked:
            return None
        if self._minimum_evidence_bytes is not None:
            minimum = self._minimum_evidence_bytes
            detail = f"Set the evidence byte limit to at least {minimum} bytes."
            return RecordedRemedy(RemedyAction.RESUME_BATCH, detail=detail)
        if self.unmeasured_ids:
            return RecordedRemedy(
                RemedyAction.RESUME_BATCH, detail="Reconcile the unmeasured batch checkpoints."
            )
        if self._journal_work:
            detail = " ".join(
                work.meaning for work in dict.fromkeys(kind for _, kind in self._journal_work)
            )
            return RecordedRemedy(RemedyAction.RESUME_BATCH, detail=detail)
        if self.failure is not None and self.remaining_ids:
            return RecordedRemedy(RemedyAction.RESUME_BATCH)
        return self._summary_recovery()

    def _summary_recovery(self) -> RecordedRemedy | None:
        if not self._summary_pending and self.summary_failure is None:
            return None
        if self.remaining_ids:
            return RecordedRemedy(RemedyAction.RESUME_BATCH)
        if self._summary_commit is CommitObservation.NOT_REQUESTED and not self._summary_pending:
            return None
        if self._summary_commit is CommitObservation.COMMITTED and not self._summary_pending:
            return RecordedRemedy(RemedyAction.VERIFY_OUTPUT)
        if self._summary_commit is CommitObservation.UNKNOWN:
            return RecordedRemedy(
                RemedyAction.RESUME_BATCH,
                detail="Check whether the final batch summary committed.",
            )
        return RecordedRemedy(RemedyAction.RESUME_BATCH, detail="Refresh the final batch summary.")

    def as_dict(self) -> JsonObject:
        """Serialize this live result."""
        return record_dict(self)

    @property
    def summary(self) -> BatchSummary | None:
        """Return the summary established by this invocation, when available."""
        if self._blocked or self.unmeasured_ids:
            return None
        return self._summary
