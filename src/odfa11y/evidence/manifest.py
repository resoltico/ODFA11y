# SPDX-License-Identifier: AGPL-3.0-only
"""Hash every file of an evidence bundle and verify the hashes later."""

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from odfa11y.capture import COPY_CHUNK_BYTES, source_digest
from odfa11y.errors import OutputOccupied, PackageError
from odfa11y.evidence.paths import MANIFEST_NAME, unsafe_reason
from odfa11y.publish import publish_file

BUNDLE_VERSION = 1
SHA256_HEX = re.compile(r"[0-9a-f]{64}")
MAX_SHOWN_NAME = 120
MAX_MANIFEST_BYTES = 8 * 1024 * 1024


class DuplicateEvidenceKey(PackageError):
    """JSON object members must have an unambiguous single value."""


@dataclass(frozen=True, slots=True)
class CheckedManifest:
    sha256: str
    files: dict[str, str]
    witness: BundleWitness | None = None


type _EntryIdentity = tuple[int, int, int, int, int, int]


def _entry_identity(path: Path) -> _EntryIdentity:
    info = path.lstat()
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


@dataclass(frozen=True, slots=True)
class BundleWitness:
    """The identities of verified artifacts and their directory namespace."""

    byte_count: int
    _files: dict[Path, _EntryIdentity]
    _directories: dict[Path, _EntryIdentity]

    def unchanged(self, root: Path) -> bool:
        """Check evidence identity without reading artifact bodies."""
        try:
            return all(
                _entry_identity(root / name) == prior for name, prior in self._directories.items()
            ) and all(_entry_identity(root / name) == prior for name, prior in self._files.items())
        except OSError:
            return False


def _directory_identities(
    root: Path, checkpoint: Callable[[], None] | None
) -> dict[Path, _EntryIdentity]:
    directories = {}
    remaining = [Path()]
    while remaining:
        relative = remaining.pop()
        directory = root / relative
        identity = _entry_identity(directory)
        if not stat.S_ISDIR(identity[2]):
            message = "A verified evidence directory changed type."
            raise PackageError(message)
        directories[relative] = identity
        with os.scandir(directory) as entries:
            for entry in entries:
                if checkpoint is not None:
                    checkpoint()
                if entry.is_dir(follow_symlinks=False):
                    remaining.append(relative / entry.name)
    return directories


def _file_identities(
    root: Path,
    names: Iterable[str],
    directories: Mapping[Path, _EntryIdentity],
    checkpoint: Callable[[], None] | None,
) -> dict[Path, _EntryIdentity]:
    files = {}
    for name in names:
        if checkpoint is not None:
            checkpoint()
        path = Path(name)
        if path.parent not in directories:
            message = "A verified evidence artifact has a missing or unsafe parent."
            raise PackageError(message)
        identity = _entry_identity(root / path)
        if not stat.S_ISREG(identity[2]):
            message = "A verified evidence artifact changed type."
            raise PackageError(message)
        files[path] = identity
    return files


def _control_identities(root: Path) -> tuple[_EntryIdentity, _EntryIdentity]:
    return _entry_identity(root), _entry_identity(root / MANIFEST_NAME)


def _capture_witness(
    root: Path,
    names: Iterable[str],
    original: tuple[_EntryIdentity, _EntryIdentity],
    checkpoint: Callable[[], None] | None,
) -> BundleWitness:
    directories = _directory_identities(root, checkpoint)
    files = _file_identities(root, (*names, MANIFEST_NAME), directories, checkpoint)
    if (directories.get(Path()), files[Path(MANIFEST_NAME)]) != original:
        message = "The evidence controls changed during verification."
        raise PackageError(message)
    return BundleWitness(sum(identity[3] for identity in files.values()), files, directories)


def write_manifest(
    directory: Path,
    names: Iterable[str],
    *,
    meter: Callable[[BinaryIO, bytes], None] | None = None,
    expected_digests: Mapping[str, str] | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> None:
    """Record the SHA-256 of the explicitly declared bundle files.

    Raises
    ------
    OutputOccupied
        A name is unsafe, or an entry is a symbolic link or not a regular file.

    """
    files: dict[str, str] = {}
    for relative in sorted(names):
        path = directory / relative
        if relative == MANIFEST_NAME:
            continue
        if reason := unsafe_reason(relative) or _kind_problem(path):
            msg = f"Cannot record {relative!r} in a bundle: {reason}"
            raise OutputOccupied(msg)
        files[relative] = (
            source_digest(path, checkpoint=checkpoint) if checkpoint else source_digest(path)
        )
    if expected_digests:
        for name, digest in expected_digests.items():
            if files.get(name) != digest:
                message = f"Staged evidence {_shown(name)!r} differs from its producer's digest."
                raise PackageError(message)
    payload = {"bundle_version": BUNDLE_VERSION, "files": files}
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    publish_file(
        directory / MANIFEST_NAME,
        lambda stream: meter(stream, encoded) if meter is not None else stream.write(encoded),
    )


def check_bundle(directory: str | Path) -> list[str]:
    """Verify a bundle against its manifest without trusting either.

    Manifest names are untrusted input: each is validated, then walked component by
    component to reject static symbolic links and unsafe paths. The bundle and its ancestor
    directory namespace must remain stable throughout verification; concurrent hostile
    replacement is outside this contract.

    Returns
    -------
    list[str]
        Problems found: unreadable or malformed manifest, unsafe, missing or modified
        files, and any unlisted file, link or special file. Empty when the bundle is intact.

    """
    _, problems = inspect_bundle(directory)
    return problems


def inspect_bundle(
    directory: str | Path,
    *,
    track_identity: bool = False,
    checkpoint: Callable[[], None] | None = None,
) -> tuple[CheckedManifest | None, list[str]]:
    root = Path(directory)
    try:
        if checkpoint is not None:
            checkpoint()
        control = _control_identities(root) if track_identity else None
        manifest = _read_manifest(root, checkpoint)
        witness = _capture_witness(root, manifest.files, control, checkpoint) if control else None
    except (OSError, PackageError, ValueError, TypeError, RecursionError) as exc:
        return None, [f"Cannot read {MANIFEST_NAME}: {exc}"]
    problems: list[str] = []
    for name, digest in sorted(manifest.files.items()):
        if checkpoint is not None:
            checkpoint()
        problem = (
            _file_problem(root, name, digest, checkpoint=checkpoint)
            if checkpoint
            else _file_problem(root, name, digest)
        )
        if problem:
            problems.append(problem)
    problems.extend(_unlisted(root, set(manifest.files), checkpoint))
    if witness is not None:
        if not witness.unchanged(root):
            problems.append("The evidence identities changed during verification.")
        manifest = CheckedManifest(manifest.sha256, manifest.files, witness)
    return manifest, problems


def _shown(name: str) -> str:
    return name if len(name) <= MAX_SHOWN_NAME else f"{name[:MAX_SHOWN_NAME]}..."


def _read_manifest(root: Path, checkpoint: Callable[[], None] | None = None) -> CheckedManifest:
    if not stat.S_ISDIR(root.lstat().st_mode):
        message = "The bundle root must be a directory without a symbolic-link leaf."
        raise PackageError(message)
    manifest, manifest_digest = read_evidence_json(
        root / MANIFEST_NAME, MAX_MANIFEST_BYTES, checkpoint=checkpoint
    )
    if not isinstance(manifest, dict) or manifest.keys() != {"bundle_version", "files"}:
        msg = "expected exactly the keys 'bundle_version' and 'files'"
        raise PackageError(msg)
    if type(manifest["bundle_version"]) is not int or manifest["bundle_version"] != BUNDLE_VERSION:
        msg = f"unsupported bundle version {manifest['bundle_version']!r}"
        raise PackageError(msg)
    files = manifest["files"]
    if not isinstance(files, dict):
        msg = "'files' must be an object"
        raise PackageError(msg)
    if len({name.casefold() for name in files}) != len(files):
        message = "Manifest paths collide on a case-insensitive file system."
        raise PackageError(message)
    for name, digest in files.items():
        if checkpoint is not None:
            checkpoint()
        if not isinstance(digest, str) or not SHA256_HEX.fullmatch(digest):
            msg = f"invalid digest for {_shown(name)!r}"
            raise PackageError(msg)
        if reason := unsafe_reason(name):
            msg = f"unsafe name {_shown(name)!r} {reason}"
            raise PackageError(msg)
    return CheckedManifest(manifest_digest, dict(files))


def read_evidence_json(
    path: Path, limit: int, *, checkpoint: Callable[[], None] | None = None
) -> tuple[object, str]:
    encoded = (
        read_evidence_bytes(path, limit, checkpoint=checkpoint)
        if checkpoint
        else read_evidence_bytes(path, limit)
    )
    return (
        json.loads(encoded.decode("utf-8"), object_pairs_hook=_no_duplicates),
        hashlib.sha256(encoded).hexdigest(),
    )


def read_evidence_bytes(
    path: Path, limit: int, *, checkpoint: Callable[[], None] | None = None
) -> bytes:
    if problem := _kind_problem(path):
        message = f"The selected record {problem}."
        raise PackageError(message)
    with path.open("rb") as stream:
        if checkpoint is None:
            encoded = stream.read(limit + 1)
        else:
            encoded = _read_checked(stream, limit, checkpoint)
    if len(encoded) > limit:
        message = "The selected record exceeds the supported size limit."
        raise PackageError(message)
    return encoded


def _read_checked(stream: BinaryIO, limit: int, checkpoint: Callable[[], None]) -> bytes:
    data = bytearray()
    while len(data) <= limit:
        checkpoint()
        chunk = stream.read(min(COPY_CHUNK_BYTES, limit + 1 - len(data)))
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            msg = f"duplicate key {key!r}"
            raise DuplicateEvidenceKey(msg)
        result[key] = value
    return result


def _kind_problem(path: Path) -> str | None:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "is a symbolic link"
    if not stat.S_ISREG(mode):
        return "is not a regular file"
    return None


def _file_problem(
    root: Path, name: str, digest: str, *, checkpoint: Callable[[], None] | None = None
) -> str | None:
    parts = name.split("/")
    current = root
    for index, part in enumerate(parts):
        current /= part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            return f"Missing: {_shown(name)}"
        except OSError as exc:
            return f"Unreadable: {_shown(name)}: {exc.strerror or type(exc).__name__}"
        if stat.S_ISLNK(mode):
            return f"Unsafe: {_shown(name)} is or passes through a symbolic link"
        wanted = stat.S_ISREG if index == len(parts) - 1 else stat.S_ISDIR
        if not wanted(mode):
            return f"Unsafe: {_shown(name)} is not a regular file"
    try:
        actual = (
            source_digest(current, checkpoint=checkpoint) if checkpoint else source_digest(current)
        )
        matches = actual == digest
    except OSError as exc:
        return f"Unreadable: {_shown(name)}: {exc.strerror or type(exc).__name__}"
    return None if matches else f"Modified: {_shown(name)}"


def _unlisted(root: Path, listed: set[str], checkpoint: Callable[[], None] | None) -> list[str]:
    problems: list[str] = []
    for current, directories, files in os.walk(root, followlinks=False):
        base = Path(current)
        problems.extend(
            f"Unsafe: {(base / name).relative_to(root).as_posix()} is a symbolic link"
            for name in sorted(directories)
            if (base / name).is_symlink()
        )
        for name in sorted(files):
            if checkpoint is not None:
                checkpoint()
            path = base / name
            relative = path.relative_to(root).as_posix()
            if relative == MANIFEST_NAME:
                continue
            problem = _kind_problem(path)
            if problem:
                problems.append(f"Unsafe: {relative} {problem}")
            elif relative not in listed:
                problems.append(f"Unlisted: {relative}")
    return problems
