# SPDX-License-Identifier: AGPL-3.0-only
"""Observe the derived batch summary within a matched journal checkpoint."""

from collections.abc import Callable
from enum import Enum, auto
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator
lazy from jsonschema.protocols import Validator

from odfa11y.batch.record import BatchSummary
from odfa11y.contracts import JsonObject, schema_for
from odfa11y.errors import IoFailure, OutputOccupied, PackageError
from odfa11y.evidence.manifest import read_evidence_json
from odfa11y.publish import publish_bytes

# This derived view is bounded independently of captured source and evidence.
MAX_SUMMARY_BYTES = 32 * 1024 * 1024
_UNBOUND_SUMMARY_VERSION = 3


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
    return Draft202012Validator(schema_for(BatchSummary))


def _read_owned_summary(directory: Path, expected: BatchSummary) -> JsonObject | None:
    """Validate the summary's version, exact journal binding and topology."""
    try:
        actual, _ = read_evidence_json(directory / "batch.json", MAX_SUMMARY_BYTES)
    except FileNotFoundError:
        return None
    except (ValueError, RecursionError, PackageError) as error:
        message = "The existing batch summary is unreadable or unsafe."
        raise OutputOccupied(message) from error
    if (
        isinstance(actual, dict)
        and type(actual.get("schema_version")) is int
        and actual["schema_version"] == _UNBOUND_SUMMARY_VERSION
    ):
        message = "The existing batch summary uses unbound version 3. Choose a fresh batch output."
        raise OutputOccupied(message)
    if (
        not isinstance(actual, dict)
        or type(actual.get("schema_version")) is not int
        or not _validator().is_valid(actual)
    ):
        message = "The existing batch summary has an unsupported format."
        raise OutputOccupied(message)
    if actual["journal_sha256"] != expected.journal_sha256:
        message = "The existing batch summary belongs to a different journal."
        raise OutputOccupied(message)
    if (
        actual["profile"] != expected.profile.value
        or actual["warning_policy"] != expected.warning_policy.value
        or [item["id"] for item in actual["items"]] != [item.id for item in expected.items]
    ):
        message = "The existing batch summary does not match the journaled batch."
        raise OutputOccupied(message)
    return actual


def observe_summary(directory: Path, expected: BatchSummary) -> SummaryCheckpoint:
    """Compare an owned summary with the canonical observed batch."""
    actual = _read_owned_summary(directory, expected)
    if actual is None:
        return SummaryCheckpoint.MISSING
    if actual == expected.as_dict():
        return SummaryCheckpoint.CURRENT
    return SummaryCheckpoint.STALE


def publish_summary(
    directory: Path, summary: BatchSummary, *, checkpoint: Callable[[], None] | None = None
) -> None:
    """Atomically publish a bounded summary, replacing only an owned one."""
    payload = summary.to_bytes()
    if len(payload) > MAX_SUMMARY_BYTES:
        message = "The batch summary exceeds its readable size limit."
        raise IoFailure(message)

    def recheck() -> None:
        _read_owned_summary(directory, summary)

    publish_bytes(
        directory / "batch.json", payload, replace=True, recheck=recheck, checkpoint=checkpoint
    )
