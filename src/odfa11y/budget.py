# SPDX-License-Identifier: AGPL-3.0-only
"""Cooperative operation deadlines and staged evidence output limits."""

from collections.abc import Callable
from dataclasses import dataclass, field
from time import monotonic

from odfa11y.errors import InvalidOption, ToolFailure
from odfa11y.tool_timeout import Timeout


class BudgetExceeded(ToolFailure):
    """The selected invocation budget cannot admit more work."""

    code = "budget-exceeded"


@dataclass(slots=True)
class Budget:
    """One invocation's budgets, shared by serial item runs when batching."""

    wall_time: float | None = None
    evidence_bytes: int | None = None
    _clock: Callable[[], float] = monotonic
    _deadline: float | None = field(init=False)
    _used: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        if self.evidence_bytes is not None and (
            type(self.evidence_bytes) is not int or self.evidence_bytes <= 0
        ):
            message = "The evidence byte limit requires a positive integer."
            raise InvalidOption(message)
        self._deadline = (
            self._clock() + Timeout(self.wall_time) if self.wall_time is not None else None
        )

    def check_time(self) -> None:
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
        if self.evidence_bytes is not None and self._used + staged > self.evidence_bytes:
            message = "The invocation evidence byte limit would be exceeded."
            raise BudgetExceeded(message)

    def retain(self, value: int) -> None:
        self.check_bytes(value)
        self.commit(value)

    def commit(self, value: int) -> None:
        self._used += value
