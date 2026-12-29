# SPDX-License-Identifier: AGPL-3.0-only
"""Select contributor inputs and verify minimal distribution inventories."""

import subprocess
import tomllib
from pathlib import PurePosixPath
lazy import tarfile
lazy from pathlib import Path

# Development outputs are absent in an untouched extracted archive. Exclude only the
# documented generated directories/files when tests subsequently run in that archive.
CACHE_DIRECTORIES = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache", ".hypothesis"})
ROOT_GENERATED_DIRECTORIES = frozenset({".git", ".venv", "build", "dist", "htmlcov"})


class SourceInventoryError(ValueError):
    """The selected release input inventory cannot be read from its source tree."""


def production_stub_error(path: PurePosixPath) -> str | None:
    """The shipped package uses checked inline typing without separate stubs."""
    if path.suffix == ".pyi":
        return f"Production type stubs are unsupported ({path}). Use inline typing."
    return None


def _extracted_names(root: Path) -> list[str]:
    names = []
    for directory, children, files in root.walk():
        excluded = CACHE_DIRECTORIES | (ROOT_GENERATED_DIRECTORIES if directory == root else set())
        children[:] = [name for name in children if name not in excluded]
        for name in files:
            if directory == root and (
                name in {"PKG-INFO", ".coverage"} or name.startswith(".coverage.")
            ):
                continue
            names.append((directory / name).relative_to(root).as_posix())
    return names


_CHECKOUT_REMEDY = (
    " Resolve the working-tree change and stage the intended paths, or qualify in a clean checkout."
)


def _indexed_paths(root: Path, prefixes: tuple[str, ...] = ()) -> tuple[str, ...]:
    """List literal index paths and refuse unresolved or nonregular selected entries."""
    result = subprocess.run(  # noqa: S603  Arguments select local Git and literal paths.
        [  # noqa: S607  Git is resolved through PATH.
            "git",
            "-C",
            str(root),
            "--literal-pathspecs",
            "ls-files",
            "--stage",
            "-z",
            "--",
            *prefixes,
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    paths = []
    for entry in result.stdout.split(b"\0")[:-1]:
        metadata, raw_path = entry.split(b"\t", 1)
        mode, _, stage = metadata.split()
        name = raw_path.decode("utf-8")
        if stage != b"0":
            message = f"Source inventory has an unmerged Git path: {name}." + _CHECKOUT_REMEDY
            raise SourceInventoryError(message)
        if mode not in {b"100644", b"100755"}:
            message = f"Source inventory requires a regular Git entry: {name}." + _CHECKOUT_REMEDY
            raise SourceInventoryError(message)
        paths.append(name)
    return tuple(paths)


def _read_source(root: Path, name: str, *, checkout: bool) -> bytes:
    path = root / name
    if path.is_symlink() or not path.is_file():
        message = f"Source inventory requires a regular file: {name}."
        if checkout:
            message += _CHECKOUT_REMEDY
        raise SourceInventoryError(message)
    return path.read_bytes()


def source_files(root: Path) -> dict[str, bytes]:
    """Read the whole contributor inventory from resolved index paths or an archive."""
    checkout = (root / ".git").exists()
    names = _indexed_paths(root) if checkout else _extracted_names(root)
    return {name: _read_source(root, name, checkout=checkout) for name in names}


def read_resolved_source(root: Path, name: str) -> bytes:
    """Read one named input with the same Git resolution and file checks as a distribution."""
    checkout = (root / ".git").exists()
    if checkout and name not in _indexed_paths(root, (name,)):
        message = f"Source inventory requires an indexed {name}." + _CHECKOUT_REMEDY
        raise SourceInventoryError(message)
    return _read_source(root, name, checkout=checkout)


def distribution_sources(root: Path) -> dict[str, bytes]:
    """Read only the resolved paths selected by the distribution include roots."""
    checkout = (root / ".git").exists()
    manifest = "pyproject.toml"
    manifest_data = read_resolved_source(root, manifest)
    project = tomllib.loads(manifest_data.decode("utf-8"))
    included = tuple(
        name.removeprefix("/")
        for name in project["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    )
    if checkout:
        names = _indexed_paths(root, included) if included else ()
    else:
        names = [
            name
            for name in _extracted_names(root)
            if any(name == prefix or name.startswith(prefix + "/") for prefix in included)
        ]
    if manifest not in names:
        message = f"Distribution include roots must select {manifest}."
        raise SourceInventoryError(message)
    return {
        name: manifest_data if name == manifest else _read_source(root, name, checkout=checkout)
        for name in names
    }


def archive_errors(archive: tarfile.TarFile, expected: dict[str, bytes], prefix: str) -> list[str]:
    """Require exact names/types/bytes, allowing only root PKG-INFO and directories.

    Returns
    -------
    list[str]
        Missing, altered, duplicate, unsafe or unexpected authored source inputs.

    """
    shipped: dict[str, bytes] = {}
    errors = []
    seen = set()
    for member in archive.getmembers():
        name = member.name.rstrip("/")
        parts = PurePosixPath(name).parts
        if name in seen:
            errors.append(f"Source archive duplicate member: {name}")
        seen.add(name)
        if (
            not parts
            or parts[0] != prefix
            or ".." in parts
            or "\\" in name
            or name != PurePosixPath(name).as_posix()
        ):
            errors.append(f"Source archive unsafe member: {name}")
            continue
        if member.isdir():
            continue
        if not member.isfile():
            errors.append(f"Source archive non-regular member: {name}")
            continue
        relative = name.removeprefix(prefix + "/")
        stream = archive.extractfile(member)
        if stream is not None and relative != "PKG-INFO":
            shipped[relative] = stream.read()
    errors.extend(
        f"Source archive file set differs from distribution inventory: {name}"
        for name in sorted(expected.keys() ^ shipped.keys())
    )
    errors.extend(
        f"Source archive file differs from distribution inventory: {name}"
        for name in sorted(expected.keys() & shipped.keys())
        if expected[name] != shipped[name]
    )
    return errors
