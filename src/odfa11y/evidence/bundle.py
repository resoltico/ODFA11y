# SPDX-License-Identifier: AGPL-3.0-only
"""Publish only declared binary, structured and textual evidence artifacts."""

import json
import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from lxml import etree

from odfa11y.budget import Budget
from odfa11y.contracts import JsonObject
from odfa11y.errors import DocumentRefusal, IoFailure, OutputOccupied
from odfa11y.evidence.manifest import write_manifest
from odfa11y.evidence.paths import unsafe_reason
from odfa11y.evidence.redact import Redactor
from odfa11y.publish import (
    CommittedOutputFailure,
    publish_directory,
    publish_file,
    require_empty_directory,
    staging_sibling,
)


@dataclass(frozen=True, slots=True)
class BinaryArtifact:
    source: Path


@dataclass(frozen=True, slots=True)
class JsonArtifact:
    value: JsonObject
    byte_limit: int | None = None


@dataclass(frozen=True, slots=True)
class TextArtifact:
    value: str


@dataclass(frozen=True, slots=True)
class HtmlArtifact:
    """A renderer that applies field-level redaction before HTML encoding."""

    render: Callable[[], str]


@dataclass(frozen=True, slots=True)
class XmlArtifact:
    data: bytes

    @classmethod
    def from_redacted(cls, root: etree._Element) -> XmlArtifact:
        return cls(etree.tostring(root, encoding="utf-8", xml_declaration=True))


type BundleArtifact = BinaryArtifact | JsonArtifact | TextArtifact | HtmlArtifact | XmlArtifact


class EvidenceSizeExceeded(DocumentRefusal):
    """A serialized evidence artifact exceeds its format's byte limit."""

    code = "evidence-size-exceeded"


class BundleCommitInterrupted(KeyboardInterrupt):
    """Interruption after the staged bundle became the destination directory."""


def require_free_directory(directory: Path) -> None:
    require_empty_directory(directory)


def write_bundle(
    directory: str | Path,
    artifacts: Mapping[str, BundleArtifact],
    redactor: Redactor,
    *,
    budget: Budget | None = None,
    expected_digests: Mapping[str, str] | None = None,
) -> None:
    target = Path(directory)
    require_empty_directory(target)
    names = tuple(artifacts)
    if len({name.casefold() for name in names}) != len(names):
        message = "Evidence artifact names collide on a case-insensitive file system"
        raise OutputOccupied(message)
    for name in names:
        if reason := unsafe_reason(name):
            message = f"Unsafe evidence artifact name {name!r}: {reason}"
            raise OutputOccupied(message)
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = staging_sibling(target)
    staged.mkdir()
    meter = _StagedBytes(budget or Budget())
    try:
        _stage_artifacts(staged, artifacts, redactor, meter, expected_digests)
        meter.budget.check_bytes(meter.total)
        staged_identity = staged.stat()
        try:
            if meter.budget.checkpoint is not None:
                publish_directory(staged, target, checkpoint=meter.budget.check_time)
            else:
                publish_directory(staged, target)
        except CommittedOutputFailure:
            meter.budget.commit(meter.total)
            raise
        except KeyboardInterrupt as interruption:
            try:
                committed = os.path.samestat(staged_identity, target.lstat())
            except OSError:
                committed = False
            if committed:
                meter.budget.commit(meter.total)
                raise BundleCommitInterrupted from interruption
            raise
        meter.budget.commit(meter.total)
    finally:
        if staged.exists():
            shutil.rmtree(staged)


def _stage_artifacts(
    staged: Path,
    artifacts: Mapping[str, BundleArtifact],
    redactor: Redactor,
    meter: _StagedBytes,
    expected_digests: Mapping[str, str] | None,
) -> None:
    try:
        for name, artifact in artifacts.items():
            publish_file(
                staged / name,
                lambda stream, name=name, artifact=artifact: _write_artifact(
                    name, artifact, stream, redactor, meter
                ),
            )
        write_manifest(
            staged,
            artifacts,
            meter=meter.write,
            expected_digests=expected_digests,
            checkpoint=meter.budget.checkpoint,
        )
    except CommittedOutputFailure as error:
        message = "Could not finish staging evidence. The evidence bundle was not published."
        raise IoFailure(message) from error


@dataclass(slots=True)
class _StagedBytes:
    budget: Budget
    total: int = 0

    def write(self, stream: BinaryIO, data: bytes) -> None:
        self.budget.check_bytes(self.total + len(data))
        written = stream.write(data)
        if written != len(data):
            message = "Evidence staging write was short."
            raise OSError(message)
        self.total += written


def _write_artifact(
    name: str, artifact: BundleArtifact, stream: BinaryIO, redactor: Redactor, meter: _StagedBytes
) -> None:
    match artifact:
        case BinaryArtifact(source=source):
            with source.open("rb") as content:
                while chunk := content.read(64 * 1024):
                    meter.write(stream, chunk)
        case JsonArtifact(value=value, byte_limit=byte_limit):
            _write_json(name, redactor.record(value), byte_limit, stream, meter)
        case TextArtifact(value=value):
            meter.write(stream, redactor.text(value).encode("utf-8"))
        case HtmlArtifact(render=render):
            meter.write(stream, render().encode("utf-8"))
        case XmlArtifact(data=data):
            meter.write(stream, data)


def _write_json(
    name: str, value: JsonObject, limit: int | None, stream: BinaryIO, meter: _StagedBytes
) -> None:
    start = meter.total
    pending = bytearray()
    encoder = json.JSONEncoder(indent=2, sort_keys=True, ensure_ascii=False)
    for fragment in encoder.iterencode(value):
        pending.extend(fragment.encode("utf-8"))
        if limit is not None and meter.total - start + len(pending) + 1 > limit:
            meter.budget.check_bytes(start + limit)
            message = (
                f"The {name} evidence record exceeds its {limit}-byte format limit. "
                "Run separately reviewed smaller source documents to produce evidence."
            )
            raise EvidenceSizeExceeded(message)
        if len(pending) >= 64 * 1024:
            meter.write(stream, bytes(pending))
            pending.clear()
    pending.extend(b"\n")
    meter.write(stream, bytes(pending))
