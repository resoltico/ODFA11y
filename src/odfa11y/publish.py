# SPDX-License-Identifier: AGPL-3.0-only
"""Durable atomic file publication and explicit directory publication policy."""

import errno
import ntpath
import os
import stat
import uuid
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from odfa11y.errors import IoFailure, OutputOccupied, Remedy, RemedyAction


class CommittedOutputFailure(IoFailure):
    """The operation published the destination before a secondary error."""

    destination: Path
    default_remedy = Remedy(RemedyAction.VERIFY_OUTPUT)


class PublicationSyncFailure(CommittedOutputFailure):
    """The destination was committed before its directory sync failed."""

    code = "publication-sync-failed"

    def __init__(self, destination: Path, error: OSError) -> None:
        self.destination = destination
        detail = IoFailure.from_oserror(error).message
        super().__init__(
            "Output was committed but durability could not be confirmed. "
            f"Verify it before retrying. {detail}"
        )


class PublicationCleanupFailure(CommittedOutputFailure):
    """The destination was committed before private staging cleanup failed."""

    code = "publication-cleanup-failed"

    def __init__(self, destination: Path, error: OSError) -> None:
        self.destination = destination
        detail = IoFailure.from_oserror(error).message
        super().__init__(
            f"Output was committed but staging cleanup failed. Verify it before retrying. {detail}"
        )


class PublicationInterruption(KeyboardInterrupt):
    """The requested destination was committed before interruption."""

    def __init__(self, destination: Path) -> None:
        super().__init__("Output was committed before interruption. Verify it before retrying.")
        self.destination = destination


def _sync_committed(destination: Path) -> None:
    try:
        _sync_directory(destination.parent)
    except OSError as error:
        raise PublicationSyncFailure(destination, error) from error


def _matches(path: Path, identity: os.stat_result) -> bool:
    try:
        return os.path.samestat(identity, path.lstat())
    except FileNotFoundError:
        return False


def require_usable_destination(destination: Path) -> None:
    if os.name == "nt" and any(
        ntpath.isreserved(part) for part in destination.parts[int(bool(destination.anchor)) :]
    ):
        message = f"Destination uses a name reserved on Windows: {destination.name}"
        raise OutputOccupied(message)


def staging_sibling(destination: Path) -> Path:
    return destination.with_name(f".odfa11y-output-{uuid.uuid4().hex}.tmp")


def require_file_destination(
    destination: Path, *, replace: bool = False, allow_replacement: bool = False
) -> None:
    require_usable_destination(destination)
    try:
        info = destination.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode):
        message = f"Destination must be a regular file, never a symlink: {destination.name}"
        raise OutputOccupied(message)
    if not replace:
        message = f"Destination already exists: {destination.name}"
        action = (
            RemedyAction.REPLACE_REGULAR_FILE if allow_replacement else RemedyAction.CHOOSE_OUTPUT
        )
        raise OutputOccupied(message, remedy=Remedy(action, destination.name))


def publish_file(
    destination: str | os.PathLike[str],
    write: Callable[[BinaryIO], object],
    *,
    replace: bool = False,
    private: bool = False,
    recheck: Callable[[], None] | None = None,
) -> Path:
    destination = Path(destination)
    temporary = staging_sibling(destination)
    original = None
    try:
        require_file_destination(destination, replace=replace)
        destination.parent.mkdir(parents=True, exist_ok=True)

        def opener(path: str, flags: int) -> int:
            return os.open(path, flags, 0o600 if private else 0o666)

        with open(temporary, "x+b", opener=opener) as stream:
            original = os.fstat(stream.fileno())
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        current = temporary.lstat()
        if not stat.S_ISREG(current.st_mode) or not os.path.samestat(original, current):
            message = "Publication staging identity changed during writing"
            raise OutputOccupied(message)
        if recheck is not None:
            recheck()
        require_file_destination(destination, replace=replace)
        try:
            _commit_file(temporary, destination, replace=replace)
            # The replacement or link is visible. Finish hidden-stage cleanup before
            # flushing the directory entry so successful publication includes both.
            original = None
            try:
                _remove_stage(temporary, current)
            except OSError as error:
                raise PublicationCleanupFailure(destination, error) from error
            _sync_committed(destination)
        except KeyboardInterrupt as error:
            if _matches(destination, current):
                raise PublicationInterruption(destination) from error
            raise
    except OSError as error:
        raise IoFailure.from_oserror(error) from error
    finally:
        if original is not None:
            _remove_stage(temporary, original)
    return destination


def publish_bytes(
    destination: Path,
    payload: bytes,
    *,
    replace: bool = False,
    private: bool = False,
    recheck: Callable[[], None] | None = None,
) -> Path:
    """Commit a complete byte payload, refusing a short staging write."""

    def write(stream: BinaryIO) -> None:
        if stream.write(payload) != len(payload):
            message = "Publication staging write was short."
            raise OSError(message)

    return publish_file(destination, write, replace=replace, private=private, recheck=recheck)


def _remove_stage(temporary: Path, original: os.stat_result) -> None:
    if _matches(temporary, original):
        temporary.unlink(missing_ok=True)


def _commit_file(temporary: Path, destination: Path, *, replace: bool) -> None:
    try:
        if replace:
            temporary.replace(destination)
        else:
            # Linking enforces exclusive creation even after the final absence check.
            os.link(temporary, destination)
    except FileExistsError as error:
        message = f"Destination appeared during publication: {destination.name}"
        raise OutputOccupied(message) from error
    except OSError as error:
        if _possible_collision(error):
            require_file_destination(destination, replace=replace)
        raise


def _possible_collision(error: OSError) -> bool:
    # On Windows, MoveFileEx can report access denied for a conflicting directory.
    # Require observed occupancy before classifying such an error as a collision.
    return error.errno in {errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR} or (
        os.name == "nt" and getattr(error, "winerror", None) in {5, 80, 145, 183}
    )


def require_empty_directory(directory: Path) -> None:
    require_usable_destination(directory)
    if directory.is_symlink() or (
        directory.exists() and (not directory.is_dir() or any(directory.iterdir()))
    ):
        message = f"Output directory must not exist or must be empty: {directory.name}"
        raise OutputOccupied(
            message, remedy=Remedy(RemedyAction.CHOOSE_EMPTY_DIRECTORY, directory.name)
        )


def publish_directory(staged: Path, destination: Path) -> None:
    try:
        require_empty_directory(destination)
        identity = staged.lstat()
        if not stat.S_ISDIR(identity.st_mode):
            message = "Publication staging must be a directory without a symbolic-link leaf."
            raise IoFailure(message)
        _sync_directory(staged)
    except OSError as error:
        raise IoFailure.from_oserror(error) from error
    try:
        try:
            if os.name == "nt":
                with suppress(FileNotFoundError):
                    destination.rmdir()
            staged.replace(destination)
        except OSError as error:
            if _possible_collision(error):
                require_empty_directory(destination)
            raise
        _sync_committed(destination)
    except OSError as error:
        raise IoFailure.from_oserror(error) from error
    except KeyboardInterrupt as error:
        if _matches(destination, identity):
            raise PublicationInterruption(destination) from error
        raise


def _sync_directory(directory: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def require_distinct(source: Path, destination: Path) -> None:
    require_usable_destination(destination)
    if source.resolve() == destination.resolve() or (
        source.exists() and destination.exists() and source.samefile(destination)
    ):
        message = f"Destination must differ from the source: {destination.name}"
        raise OutputOccupied(
            message, remedy=Remedy(RemedyAction.CHOOSE_DISTINCT_FILE, destination.name)
        )
