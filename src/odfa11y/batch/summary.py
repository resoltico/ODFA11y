# SPDX-License-Identifier: AGPL-3.0-only
"""Observe the derived batch summary within a matched journal checkpoint."""

from enum import Enum, auto
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator
lazy from jsonschema.protocols import Validator

from odfa11y.batch.record import BatchRecord
from odfa11y.contracts import schema_for
from odfa11y.errors import OutputOccupied, PackageError
from odfa11y.evidence.manifest import read_evidence_json

# This derived view is bounded independently of captured source and evidence.
MAX_SUMMARY_BYTES = 32 * 1024 * 1024


class SummaryCheckpoint(Enum):
    MISSING = auto()
    STALE = auto()
    CURRENT = auto()

    @property
    def meaning(self) -> str:
        return {
            self.MISSING: "The batch has no published summary.",
            self.STALE: "The published summary represents an earlier batch checkpoint.",
            self.CURRENT: "The published summary matches the observed batch checkpoint.",
        }[self]


@cache
def _validator() -> Validator:
    return Draft202012Validator(schema_for(BatchRecord))


def observe_summary(directory: Path, expected: BatchRecord) -> SummaryCheckpoint:
    """Compare a recognized summary with the canonical observed batch."""
    try:
        actual, _ = read_evidence_json(directory / "batch.json", MAX_SUMMARY_BYTES)
    except FileNotFoundError:
        return SummaryCheckpoint.MISSING
    except (ValueError, RecursionError, PackageError) as error:
        message = "The existing batch summary is unreadable or unsafe."
        raise OutputOccupied(message) from error
    if not isinstance(actual, dict) or not _validator().is_valid(actual):
        message = "The existing batch summary has an unsupported format."
        raise OutputOccupied(message)
    if (
        actual["profile"] != expected.profile.value
        or actual["warning_policy"] != expected.warning_policy.value
        or [item["id"] for item in actual["items"]] != [item.id for item in expected.items]
    ):
        message = "The existing batch summary does not match the journaled batch."
        raise OutputOccupied(message)
    if actual == expected.summary_dict():
        return SummaryCheckpoint.CURRENT
    return SummaryCheckpoint.STALE
