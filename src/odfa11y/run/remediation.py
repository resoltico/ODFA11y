# SPDX-License-Identifier: AGPL-3.0-only
"""Portable observations of an attempted guarded remediation."""

from dataclasses import dataclass
from typing import Annotated

from odfa11y.contracts import Range
from odfa11y.decisions.edit import Status
from odfa11y.errors import PackageError
from odfa11y.remediate.catalogue import registered_kinds
from odfa11y.remediate.result import RemediationResult
from odfa11y.remediate.schema_assurance import SchemaChange
from odfa11y.remediate.violations import ViolationKind
from odfa11y.targets import TargetPath


@dataclass(frozen=True, slots=True)
class EditObservation:
    kind_id: str
    decision_target: TargetPath | None
    target: str | None
    status: Status
    count: Annotated[int, Range(minimum=0)]
    attempted: bool

    @property
    def label(self) -> str:
        return self.status.value if self.attempted else "did not run"


@dataclass(frozen=True, slots=True)
class UnansweredObservation:
    kind_id: str
    target: TargetPath | None
    stale: bool
    declined: bool

    def __post_init__(self) -> None:
        kind = registered_kinds().get(self.kind_id)
        if kind is None or not kind.scope.accepts(self.target):
            message = "A recorded unanswered question has an unsupported kind or target scope."
            raise PackageError(message)


@dataclass(frozen=True, slots=True)
class RemediationObservation:
    edits: tuple[EditObservation, ...]
    schema: SchemaChange
    violations: tuple[ViolationKind, ...]
    unanswered: tuple[UnansweredObservation, ...]

    @classmethod
    def from_result(cls, result: RemediationResult) -> RemediationObservation:
        return cls(
            tuple(
                EditObservation(
                    item.kind_id,
                    item._decision_target,
                    item.target,
                    item.status,
                    item.count,
                    item._attempted,
                )
                for item in result.outcomes
            ),
            result._schema.change,
            tuple(item.kind for item in result.violations),
            tuple(
                UnansweredObservation(item.kind_id, item.target, item.stale, item.declined)
                for item in result.unanswered
            ),
        )

    @property
    def accepted(self) -> bool:
        return not self.violations
