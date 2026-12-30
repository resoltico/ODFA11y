# SPDX-License-Identifier: AGPL-3.0-only
"""Immutable batch snapshots derive acceptance from runs and preparation failures."""

import json
from dataclasses import dataclass, field
from typing import Literal
lazy from pathlib import Path

from odfa11y.batch.journal import CompletedRun
from odfa11y.contracts import JsonProperty, record_dict
from odfa11y.errors import RemedyAction
from odfa11y.evidence.failure import RecordedFailure, RecordedRemedy
from odfa11y.publish import publish_file
from odfa11y.run.record import RunRecord, StageResult
from odfa11y.status import CommitObservation, OutcomeKind, Profile, WarningPolicy, combine_statuses
lazy from odfa11y.contracts import JsonObject
lazy from odfa11y.progress import ProgressDeliveryFailure, Stage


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
    def status(self) -> Literal["pending", "running", "recorded", "refused", "interrupted"]:
        """Describe invocation lifetime, deriving acceptance from its actual result."""
        if self._interrupted:
            return "interrupted"
        if self._result is not None:
            return "refused" if isinstance(self._result, RecordedFailure) else "recorded"
        if self._checkpoint_failure is not None:
            return "refused"
        return "running" if self._started else "pending"


@dataclass(frozen=True, slots=True)
class BatchRecord:
    """One durable snapshot of independently executed batch items."""

    profile: Profile
    items: tuple[BatchItemResult, ...] = ()
    _complete: bool = False
    _interrupted: bool = False
    warning_policy: WarningPolicy = WarningPolicy.REVIEW
    failure: RecordedFailure | None = None
    summary_failure: RecordedFailure | None = None
    _progress_failures: tuple[ProgressDeliveryFailure, ...] = ()

    _root_commit: CommitObservation = field(default=CommitObservation.NOT_REQUESTED, compare=False)
    _blocked: bool = field(default=False, compare=False)
    _summary_commit: CommitObservation = field(default=CommitObservation.UNKNOWN, compare=False)
    _initial_summary_commit: CommitObservation = field(
        default=CommitObservation.NOT_REQUESTED, compare=False
    )

    @property
    def publications(self) -> dict[str, CommitObservation]:
        """Report the initialized root, item evidence, and each summary write separately."""
        if any(item.evidence is not None for item in self.items):
            items = CommitObservation.COMMITTED
        elif any(item._checkpoint_failure or item.status == "interrupted" for item in self.items):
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

    @property
    def strict(self) -> bool:
        return self.warning_policy.strict

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        item_outcomes = (item.outcome_kind or OutcomeKind.PASSED for item in self.items)
        return combine_statuses((
            *item_outcomes,
            *(failure.outcome_kind for failure in (self.failure, self.summary_failure) if failure),
        ))

    @JsonProperty
    def status(self) -> Literal["running", "completed", "failed", "interrupted"]:
        if self._interrupted:
            return "interrupted"
        if self.failure or self.summary_failure or self._complete:
            return "failed" if self.outcome_kind else "completed"
        return "running"

    @JsonProperty
    def schema_version(self) -> Literal[3]:
        return 3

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
        if (
            self._root_commit is CommitObservation.COMMITTED
            and not self._blocked
            and (
                self.summary_failure is not None
                or (self.failure is not None and self.remaining_ids)
            )
        ):
            return RecordedRemedy(RemedyAction.RESUME_BATCH)
        return None

    def as_dict(self) -> JsonObject:
        """Serialize summary facts without duplicating the per-run evidence records."""
        return record_dict(self)

    def publish(self, output: Path) -> None:
        """Atomically replace batch.json while retaining the previous valid snapshot on failure."""
        payload = (json.dumps(self.as_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8")
        publish_file(output / "batch.json", lambda stream: stream.write(payload), replace=True)
