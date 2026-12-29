# SPDX-License-Identifier: AGPL-3.0-only
"""Differential assurance between independently measured document states."""

from dataclasses import dataclass, field
from typing import Literal

from odfa11y.errors import PackageError
from odfa11y.odf.schema import MeasuredSchema, SchemaSummary, UnavailableSchema


@dataclass(frozen=True, slots=True)
class CompletedSchemaCheck:
    candidate: MeasuredSchema
    new_count: int

    def __post_init__(self) -> None:
        if type(self.new_count) is not int or not 0 <= self.new_count <= self.candidate.count:
            message = "The regression total exceeds the candidate schema violations or is invalid."
            raise PackageError(message)

    @property
    def status(self) -> Literal["passed", "failed"]:
        return "failed" if self.new_count else "passed"


@dataclass(frozen=True, slots=True)
class SkippedSchemaCheck:
    candidate: UnavailableSchema | None
    new_count: None = field(default=None, init=False)

    @property
    def status(self) -> Literal["skipped"]:
        return "skipped"


type SchemaChange = CompletedSchemaCheck | SkippedSchemaCheck


@dataclass(frozen=True, slots=True)
class SchemaTransition:
    source: SchemaSummary
    change: SchemaChange

    def __post_init__(self) -> None:
        if isinstance(self.change, CompletedSchemaCheck):
            minimum_new = max(0, self.change.candidate.count - (self.source.count or 0))
            if self.change.new_count < minimum_new:
                message = "Remediation schema counts contradict the regression total."
                raise PackageError(message)
