# SPDX-License-Identifier: AGPL-3.0-only
"""Durable per-item outcomes and reconciliation of sealed item evidence."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from odfa11y.contracts import JsonObject, decode, record_dict
from odfa11y.errors import IoFailure, OutputOccupied, PackageError
from odfa11y.evidence.failure import RecordedFailure
from odfa11y.evidence.manifest import BundleWitness, inspect_bundle, read_evidence_json
from odfa11y.progress import Stage
from odfa11y.publish import publish_bytes
from odfa11y.run.verification import check_run_artifacts, read_run
from odfa11y.status import OutcomeKind

MAX_JOURNAL_RECORD = 1024 * 1024


@dataclass(frozen=True, slots=True)
class CompletedRun:
    """The terminal facts of a sealed run, available after process restart."""

    digest: str
    outcome_kind: OutcomeKind
    failed_stage: Stage | None


@dataclass(frozen=True, slots=True)
class VerifiedEvidence:
    """Verified retained evidence and its invocation-local namespace witness."""

    completed: CompletedRun
    witness: BundleWitness

    @property
    def byte_count(self) -> int:
        return self.witness.byte_count

    def unchanged(self, directory: Path) -> bool:
        """Check reuse without reading evidence bodies again."""
        return self.witness.unchanged(directory)


@dataclass(frozen=True, slots=True)
class ItemEntry:
    schema_version: Literal[1]
    binding: str
    outcome: CompletedRun | RecordedFailure


def digest_of(value: JsonObject) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def write_json(path: Path, value: JsonObject, *, limit: int | None = None) -> None:
    encoded = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")
    if limit is not None and len(encoded) > limit:
        message = "The batch journal identity exceeds its readable size limit."
        raise IoFailure(message)
    publish_bytes(path, encoded)


def terminal(path: Path, binding: str, outcome: CompletedRun | RecordedFailure) -> None:
    write_json(path, record_dict(ItemEntry(1, binding, outcome)))


def read_terminal(path: Path, binding: str) -> CompletedRun | RecordedFailure | None:
    if not path.exists() and not path.is_symlink():
        return None
    try:
        value, _ = read_evidence_json(path, MAX_JOURNAL_RECORD)
        entry = decode(ItemEntry, value, label="batch item", error=PackageError)
    except (OSError, ValueError, RecursionError, PackageError) as error:
        message = "A batch terminal journal record is unreadable or unsupported."
        raise OutputOccupied(message) from error
    if entry.binding != binding:
        message = "A batch terminal journal record has the wrong identity."
        raise OutputOccupied(message)
    return entry.outcome


def verified_run(
    directory: Path,
    *,
    binding: str,
    source_sha256: str | None,
    checkpoint: Callable[[], None] | None = None,
) -> VerifiedEvidence:
    manifest, problems = inspect_bundle(directory, track_identity=True, checkpoint=checkpoint)
    if manifest is None or manifest.witness is None or problems:
        message = "An occupied batch item does not contain intact published evidence."
        raise OutputOccupied(message)
    run = read_run(directory, manifest, checkpoint=checkpoint)
    if (
        run.batch_binding != binding
        or run.source_sha256 != source_sha256
        or check_run_artifacts(directory, run, manifest, checkpoint=checkpoint)
        or not manifest.witness.unchanged(directory)
    ):
        message = "An occupied batch item does not match the journaled run."
        raise OutputOccupied(message)
    failed = run.failed_stage
    completed = CompletedRun(manifest.sha256, run.outcome_kind, Stage(failed) if failed else None)
    return VerifiedEvidence(completed, manifest.witness)
