# SPDX-License-Identifier: AGPL-3.0-only
"""Own the captured distributions and publish their complete draft bundle."""

import hashlib
import json
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
lazy from collections.abc import Generator

from odfa11y.capture import CapturedSource, capture_source
from odfa11y.errors import OutputOccupied, PackageError
from odfa11y.publish import publish_bytes, publish_directory, publish_file
from tools.release_checksums import (
    CHECKSUM_RECEIPT_NAME,
    MAX_CHECKSUM_RECEIPT_BYTES,
    distribution_receipt,
)

MAX_DISTRIBUTION_BYTES = 256 * 1024 * 1024
DRAFT_NOTES = "release-notes.md"
DRAFT_QUALIFICATION = "qualification.json"
DRAFT_QUALIFICATION_FORMAT = "odfa11y-draft-qualification/1"
DRAFT_MEMBER_COUNT = 5
MAX_QUALIFICATION_BYTES = 4096


def _qualification_receipt(version: str, notes: bytes, checksums: bytes) -> bytes:
    record = {
        "format": DRAFT_QUALIFICATION_FORMAT,
        "version": version,
        "notes_sha256": hashlib.sha256(notes).hexdigest(),
        "checksums_sha256": hashlib.sha256(checksums).hexdigest(),
    }
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()


def distribution_pair(directory: Path) -> tuple[Path, Path]:
    """Select the one wheel and source archive under qualification."""
    directory = directory.resolve()
    wheels = list(directory.glob("*.whl"))
    archives = list(directory.glob("*.tar.gz"))
    if len(wheels) != 1 or len(archives) != 1:
        message = "Release requires exactly one wheel and one source archive"
        raise ValueError(message)
    return wheels[0], archives[0]


@dataclass(frozen=True, slots=True)
class ReleaseArtifacts:
    originals: tuple[Path, Path]
    wheel: CapturedSource
    archive: CapturedSource

    @property
    def digests(self) -> dict[str, str]:
        return {source.path.name: source.digest for source in (self.wheel, self.archive)}

    def require_originals(self) -> None:
        """Refuse a different pair at the caller's original artifact paths."""
        try:
            unchanged = distribution_pair(self.originals[0].parent) == self.originals and all(
                _matches(path, selected)
                for path, selected in zip(self.originals, (self.wheel, self.archive), strict=True)
            )
        except OSError, ValueError, PackageError:
            unchanged = False
        if not unchanged:
            message = (
                "Release artifact paths changed after capture. Qualify the current pair again."
            )
            raise ValueError(message)

    def publish_draft(self, destination: Path, *, version: str, notes: bytes) -> str:
        """Commit the qualified artifacts, notes and checksums as one directory."""
        if destination.exists() or destination.is_symlink():
            message = "A draft bundle requires a fresh output directory."
            raise OutputOccupied(message)
        receipt = distribution_receipt(self.digests)
        qualification = _qualification_receipt(version, notes, receipt)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="odfa11y-draft-", dir=destination.parent) as tmp:
            staged = Path(tmp) / "bundle"
            staged.mkdir()
            for captured in (self.wheel, self.archive):
                with captured.path.open("rb") as source:
                    publish_file(
                        staged / captured.path.name,
                        lambda output: shutil.copyfileobj(source, output),
                    )
            publish_bytes(staged / DRAFT_NOTES, notes)
            publish_bytes(staged / CHECKSUM_RECEIPT_NAME, receipt)
            publish_bytes(staged / DRAFT_QUALIFICATION, qualification)
            publish_directory(staged, destination)
        return hashlib.sha256(qualification).hexdigest()


def _matches(original: Path, selected: CapturedSource) -> bool:
    with capture_source(original, limit=MAX_DISTRIBUTION_BYTES) as current:
        return (current.identity, current.digest) == (selected.identity, selected.digest)


@contextmanager
def capture_distributions(wheel: Path, archive: Path) -> Generator[ReleaseArtifacts]:
    """Keep private, bounded regular-file copies for the whole release check."""
    with (
        capture_source(wheel, limit=MAX_DISTRIBUTION_BYTES) as selected_wheel,
        capture_source(archive, limit=MAX_DISTRIBUTION_BYTES) as selected_archive,
    ):
        yield ReleaseArtifacts((wheel, archive), selected_wheel, selected_archive)


@dataclass(frozen=True, slots=True)
class DraftBundle:
    """The locally reconciled bytes selected for one draft or published release."""

    wheel: tuple[str, bytes]
    archive: tuple[str, bytes]
    checksums: bytes
    notes: str
    tag: str
    identity: str

    @property
    def assets(self) -> dict[str, bytes]:
        return dict((self.wheel, self.archive, (CHECKSUM_RECEIPT_NAME, self.checksums)))

    @property
    def members(self) -> dict[str, str]:
        return {
            "wheel": self.wheel[0],
            "archive": self.archive[0],
            "checksums": CHECKSUM_RECEIPT_NAME,
            "notes": DRAFT_NOTES,
            "identity": self.identity,
        }


def _check_qualification(
    receipt: bytes, *, tag: str, expected_identity: str, notes: bytes, checksums: bytes
) -> str:
    try:
        record = json.loads(receipt)
    except (ValueError, RecursionError) as error:
        message = "Malformed draft qualification receipt. Requalify the draft bundle."
        raise ValueError(message) from error
    if not isinstance(record, dict) or record.get("format") != DRAFT_QUALIFICATION_FORMAT:
        message = "Unsupported draft qualification receipt. Requalify the draft bundle."
        raise ValueError(message)
    version = record.get("version")
    if not isinstance(version, str) or not version or tag != f"v{version}":
        message = "Requested tag does not match the qualified package version."
        raise ValueError(message)
    if receipt != _qualification_receipt(version, notes, checksums):
        message = (
            "Draft qualification receipt does not match the exact notes and distribution checksums."
        )
        raise ValueError(message)
    identity = hashlib.sha256(receipt).hexdigest()
    if identity != expected_identity:
        message = "Draft bundle identity changed since qualification."
        raise ValueError(message)
    return identity


def read_draft_bundle(directory: Path, *, tag: str, expected_identity: str) -> DraftBundle:
    """Capture one bundle and verify its release identity and checksum receipts."""
    directory = directory.resolve(strict=True)
    members = tuple(islice(directory.iterdir(), DRAFT_MEMBER_COUNT + 1))
    qualification = directory / DRAFT_QUALIFICATION
    if qualification not in members:
        message = "Draft qualification receipt is missing. Requalify the draft bundle."
        raise ValueError(message)
    if len(members) != DRAFT_MEMBER_COUNT or any(member.is_symlink() for member in members):
        message = "Draft bundle requires exactly five regular, non-symlink members."
        raise ValueError(message)
    wheel, archive = distribution_pair(directory)
    notes = directory / DRAFT_NOTES
    checksums = directory / CHECKSUM_RECEIPT_NAME
    if set(members) != {wheel, archive, notes, checksums, qualification}:
        message = "Draft bundle requires its exact notes, checksum and qualification members."
        raise ValueError(message)
    with capture_distributions(wheel, archive) as distributions:
        checksum_bytes = _read_bundle_member(checksums, limit=MAX_CHECKSUM_RECEIPT_BYTES)
        if checksum_bytes != distribution_receipt(distributions.digests):
            message = "Draft SHA256SUMS does not match the captured wheel and source archive."
            raise ValueError(message)
        notes_bytes = _read_bundle_member(notes)
        identity = _check_qualification(
            _read_bundle_member(qualification, limit=MAX_QUALIFICATION_BYTES),
            tag=tag,
            expected_identity=expected_identity,
            notes=notes_bytes,
            checksums=checksum_bytes,
        )
        _require_bundle_member(wheel, distributions.wheel)
        _require_bundle_member(archive, distributions.archive)
        return DraftBundle(
            (wheel.name, distributions.wheel.path.read_bytes()),
            (archive.name, distributions.archive.path.read_bytes()),
            checksum_bytes,
            notes_bytes.decode("utf-8"),
            tag,
            identity,
        )


def _read_bundle_member(path: Path, *, limit: int = MAX_DISTRIBUTION_BYTES) -> bytes:
    with capture_source(path, limit=limit) as selected:
        _require_bundle_member(path, selected)
        return selected.path.read_bytes()


def _require_bundle_member(path: Path, member: CapturedSource) -> None:
    if member.identity.path != path:
        message = "A draft bundle member resolved outside its selected path."
        raise ValueError(message)
