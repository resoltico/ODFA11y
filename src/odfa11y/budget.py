# SPDX-License-Identifier: AGPL-3.0-only
"""Cooperative operation deadlines and staged evidence output limits."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from time import monotonic

from odfa11y.errors import Failure, InvalidOption, ToolFailure
from odfa11y.tool_timeout import Timeout

# Resolved limits are exchanged as JSON numbers, including with binary64 clients.
MAX_EVIDENCE_BYTES = (1 << 53) - 1


def evidence_byte_limit(value: object) -> int | None:
    """Validate a positive byte limit that is exact in interoperable JSON."""
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= MAX_EVIDENCE_BYTES:
        message = f"The evidence byte limit requires an integer from 1 to {MAX_EVIDENCE_BYTES}."
        raise InvalidOption(message)
    return value


class Cancelled(KeyboardInterrupt):
    """An explicit cooperative stop at an owned checkpoint."""

    def __init__(self) -> None:
        super().__init__("Command interrupted.")

    def as_record(self) -> Failure:
        return replace(
            ToolFailure("Command interrupted.").as_record(), code="operation-interrupted"
        )


@dataclass(slots=True)
class CancelRequest:
    """One invocation-local request. Signal handlers only set its latch."""

    requested: bool = field(default=False, init=False)
    observed: bool = field(default=False, init=False)

    def request(self) -> None:
        self.requested = True

    def check(self) -> None:
        if self.requested:
            self.observed = True
            raise Cancelled


class BudgetExceeded(ToolFailure):
    """The selected invocation budget cannot admit more work."""

    code = "budget-exceeded"


class EvidenceBudgetExceeded(BudgetExceeded):
    """The evidence byte limit cannot admit the requested total."""

    def __init__(self, required_bytes: int) -> None:
        super().__init__("The invocation evidence byte limit would be exceeded.")
        self.required_bytes = required_bytes


@dataclass(slots=True)
class Budget:
    """One invocation's budgets, shared by serial item runs when batching."""

    wall_time: float | None = None
    evidence_bytes: int | None = None
    _clock: Callable[[], float] = monotonic
    checkpoint: Callable[[], None] | None = field(default=None, kw_only=True)
    _deadline: float | None = field(init=False)
    _used: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        evidence_byte_limit(self.evidence_bytes)
        self._deadline = (
            self._clock() + Timeout(self.wall_time) if self.wall_time is not None else None
        )

    def check_cancellation(self) -> None:
        if self.checkpoint is not None:
            self.checkpoint()

    def check_time(self) -> None:
        # A latched cancellation takes precedence at this checkpoint.
        self.check_cancellation()
        if self._deadline is not None and self._clock() >= self._deadline:
            message = "The invocation wall-time budget expired."
            raise BudgetExceeded(message)

    def call_timeout(self, per_call: float) -> float:
        self.check_time()
        if self._deadline is None:
            return per_call
        left = self._deadline - self._clock()
        if left <= 0:
            message = "The invocation wall-time budget expired."
            raise BudgetExceeded(message)
        return min(per_call, left)

    def check_bytes(self, staged: int) -> None:
        self.check_time()
        total = self._used + staged
        if self.evidence_bytes is not None and total > self.evidence_bytes:
            raise EvidenceBudgetExceeded(total)

    def retain(self, value: int) -> None:
        self.check_bytes(value)
        self.commit(value)

    def commit(self, value: int) -> None:
        self._used += value
