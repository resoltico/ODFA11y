# SPDX-License-Identifier: AGPL-3.0-only
"""Require version tags and distribution metadata to agree before a draft release."""

import argparse
import email
import hashlib
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
lazy from email.message import Message

from odfa11y.errors import OdfA11yError
from odfa11y.publish import publish_bytes, require_distinct, require_file_destination
from tools.qualify_build import qualification_inputs, qualify
from tools.release_artifacts import capture_distributions, distribution_pair
from tools.source_inventory import (
    archive_errors,
    distribution_sources,
    production_stub_error,
    read_resolved_source,
)


@dataclass(frozen=True, slots=True)
class ReleaseCheck:
    errors: list[str] = field(default_factory=list)
    draft_identity: str | None = None


def check_release(
    tag: str | None,
    directory: Path,
    *,
    notes_output: Path | None = None,
    qualify_build: bool = False,
    draft_bundle: Path | None = None,
) -> ReleaseCheck:
    """Verify distributions and optionally publish notes or a complete draft bundle.

    Returns
    -------
    ReleaseCheck
        Inspection errors or the identity of the qualified draft bundle, when requested.

    """
    if draft_bundle is not None:
        if notes_output is not None:
            return ReleaseCheck(["Choose either a draft bundle or a standalone notes output."])
        if not qualify_build:
            return ReleaseCheck(["Publishing a draft bundle requires full qualification."])
    root = Path(__file__).resolve().parents[1]
    inputs = distribution_sources(root)
    manifest = inputs["pyproject.toml"]
    project = tomllib.loads(manifest.decode("utf-8"))["project"]
    version = project["version"]
    if tag is not None and tag != f"v{version}":
        return ReleaseCheck([f"Tag {tag!r} must match package version v{version}"])
    try:
        wheel, archive = distribution_pair(directory)
    except ValueError as error:
        return ReleaseCheck([str(error)])
    smoke_inputs = qualification_inputs(root, manifest) if qualify_build else {}
    notes, target = _release_notes(
        root,
        version,
        (wheel, archive),
        inputs.keys() | smoke_inputs.keys(),
        notes_output=notes_output,
        draft_bundle=draft_bundle,
    )
    with capture_distributions(wheel, archive) as artifacts:
        errors = _check_artifacts(artifacts.wheel.path, artifacts.archive.path, inputs, project)
        if errors:
            return ReleaseCheck(errors)
        if qualify_build:
            qualify(artifacts, project=project, inputs=smoke_inputs)
        artifacts.require_originals()
        if draft_bundle is not None:
            identity = artifacts.publish_draft(
                draft_bundle.parent.resolve() / draft_bundle.name, version=version, notes=notes
            )
            return ReleaseCheck(draft_identity=identity)
        if target is not None:
            publish_bytes(target, notes, replace=True)
    return ReleaseCheck()


def _release_notes(
    root: Path,
    version: str,
    artifacts: tuple[Path, Path],
    sources: set[str],
    *,
    notes_output: Path | None,
    draft_bundle: Path | None,
) -> tuple[bytes, Path | None]:
    if notes_output is None and draft_bundle is None:
        return b"", None
    changelog = "CHANGELOG.md"
    section = extract_release_notes(read_resolved_source(root, changelog).decode("utf-8"), version)
    notes = (section + "\n").encode("utf-8")
    if notes_output is None:
        return notes, None
    target = notes_output.parent.resolve() / notes_output.name
    for source in (*artifacts, *(root / name for name in sorted(sources | {changelog}))):
        require_distinct(source, target)
    require_file_destination(target, replace=True)
    return notes, target


def _check_artifacts(
    wheel_path: Path, archive_path: Path, inputs: dict[str, bytes], project: dict
) -> list[str]:
    package = {
        name.removeprefix("src/"): data
        for name, data in inputs.items()
        if name.startswith("src/odfa11y/")
    }
    errors: list[str] = []
    with zipfile.ZipFile(wheel_path) as wheel:
        names = [name for name in wheel.namelist() if name.endswith(".dist-info/METADATA")]
        if len(names) != 1:
            return ["Wheel must contain exactly one package metadata record"]
        metadata = email.message_from_bytes(wheel.read(names[0]))
        errors.extend(_metadata_errors(metadata, project))
        errors.extend(_wheel_license_errors(wheel, inputs, project["license-files"]))
        errors.extend(_wheel_inventory_errors(wheel, package, project["license-files"]))
    with tarfile.open(archive_path) as archive:
        names = [
            member
            for member in archive.getmembers()
            if member.name.count("/") == 1 and member.name.endswith("/PKG-INFO")
        ]
        if len(names) != 1:
            return [*errors, "Source archive must contain exactly one package metadata record"]
        stream = archive.extractfile(names[0])
        if stream is None:
            return [*errors, "Source archive metadata is not a regular file"]
        errors.extend(_metadata_errors(email.message_from_bytes(stream.read()), project))
        prefix = names[0].name.removesuffix("/PKG-INFO")
        errors.extend(_sdist_inventory_errors(archive, package, prefix))
        errors.extend(archive_errors(archive, inputs, prefix))
    return errors


def _wheel_license_errors(
    wheel: zipfile.ZipFile, inputs: dict[str, bytes], license_files: list[str]
) -> list[str]:
    errors = []
    for relative in license_files:
        found = [name for name in wheel.namelist() if name.endswith(f"/licenses/{relative}")]
        if len(found) != 1 or wheel.read(found[0]) != inputs.get(relative):
            errors.append(f"Wheel {relative} does not match the repository file")
    return errors


def _wheel_inventory_errors(
    wheel: zipfile.ZipFile, expected: dict[str, bytes], license_files: list[str]
) -> list[str]:
    shipped = {
        name: wheel.read(name)
        for name in wheel.namelist()
        if name.startswith("odfa11y/") and not name.endswith("/")
    }
    errors = _package_errors(shipped, expected, "Wheel")
    seen = set()
    for name in wheel.namelist():
        canonical = name.rstrip("/")
        path = PurePosixPath(canonical)
        if (
            name in seen
            or path.is_absolute()
            or ".." in path.parts
            or "\\" in name
            or path.as_posix() != canonical
        ):
            errors.append(f"Wheel duplicate or unsafe member: {name}")
        seen.add(name)
        if (
            not name.endswith("/")
            and not name.startswith("odfa11y/")
            and (".dist-info/" not in name or not _wheel_metadata_name(name, license_files))
        ):
            errors.append(f"Wheel unexpected authored member: {name}")
    return errors


def _wheel_metadata_name(name: str, license_files: list[str]) -> bool:
    prefix, _, relative = name.partition(".dist-info/")
    allowed = {"METADATA", "WHEEL", "RECORD", "entry_points.txt"}
    allowed.update("licenses/" + path for path in license_files)
    return "/" not in prefix and relative in allowed


def _sdist_inventory_errors(
    archive: tarfile.TarFile, expected: dict[str, bytes], prefix: str
) -> list[str]:
    package_prefix = f"{prefix}/src/"
    shipped: dict[str, bytes] = {}
    for member in archive.getmembers():
        if member.isfile() and member.name.startswith(f"{package_prefix}odfa11y/"):
            stream = archive.extractfile(member)
            if stream is not None:
                shipped[member.name.removeprefix(package_prefix)] = stream.read()
    return _package_errors(shipped, expected, "Source archive")


def _package_errors(shipped: dict[str, bytes], expected: dict[str, bytes], kind: str) -> list[str]:
    """Compare package bytes with source and normative schema digests.

    Returns
    -------
    list[str]
        Missing, unexpected, altered or unverified package files.

    """
    errors = [
        f"{kind} file set differs from src/odfa11y: {name}"
        for name in sorted(expected.keys() ^ shipped.keys())
    ]
    errors.extend(
        f"{kind}: {problem}"
        for name in sorted(shipped)
        if (problem := production_stub_error(PurePosixPath(name)))
    )
    errors.extend(
        f"{kind} package file differs from source: {name}"
        for name in sorted(expected.keys() & shipped.keys())
        if expected[name] != shipped[name]
    )
    provenance = expected.get("odfa11y/odf/schemas/PROVENANCE.toml")
    if provenance is None:
        return [*errors, "Distribution snapshot lacks the normative schema provenance"]
    recorded = tomllib.loads(provenance.decode("utf-8"))
    for name, entry in recorded.items():
        relative = f"odfa11y/odf/schemas/{name}"
        if relative in shipped and hashlib.sha256(shipped[relative]).hexdigest() != entry["sha256"]:
            errors.append(f"{kind} schema does not match its normative digest: {name}")
    return errors


def extract_release_notes(changelog: str, version: str) -> str:
    """Extract the matching changelog section without rewriting its Markdown.

    Returns
    -------
    str
        The section including its heading, with only outer whitespace trimmed.

    Raises
    ------
    ValueError
        The requested version section is missing or appears more than once.

    """
    lines = changelog.splitlines(keepends=True)
    heading = f"## [{version}]"
    starts = [
        index
        for index, line in enumerate(lines)
        if line.rstrip("\r\n") == heading or line.startswith(heading + " ")
    ]
    if not starts:
        msg = f"CHANGELOG.md has no section for {version}"
        raise ValueError(msg)
    if len(starts) != 1:
        msg = f"CHANGELOG.md has multiple sections for {version}"
        raise ValueError(msg)
    start = starts[0]
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    return "".join(lines[start:end]).strip()


def _metadata_errors(metadata: Message, project: dict[str, object]) -> list[str]:
    expected = {
        "Name": project["name"],
        "Version": project["version"],
        "Requires-Python": project["requires-python"],
        "License-Expression": project["license"],
    }
    return [
        f"Distribution {field} is {metadata[field]!r}; expected {value!r}"
        for field, value in expected.items()
        if metadata[field] != value
    ]


def main() -> int:
    """Report inconsistent release inputs and return their status.

    Returns
    -------
    int
        Zero for consistent inputs; one for invalid artifacts or metadata.

    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", nargs="?", help="Expected version tag. Required without --qualify.")
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--qualify",
        action="store_true",
        help="Require reproducible rebuild and installed-wheel checks.",
    )
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument(
        "--notes-output", type=Path, help="Write the exact matching changelog section."
    )
    outputs.add_argument(
        "--draft-bundle",
        type=Path,
        help="Publish artifacts, notes and checksums in a fresh directory.",
    )
    args = parser.parse_args()
    if args.tag is None and not args.qualify:
        parser.error("a release tag is required without --qualify")
    try:
        result = check_release(
            args.tag,
            args.directory,
            notes_output=args.notes_output,
            qualify_build=args.qualify,
            draft_bundle=args.draft_bundle,
        )
    except (
        OSError,
        ValueError,
        OdfA11yError,
        zipfile.BadZipFile,
        tarfile.TarError,
        subprocess.SubprocessError,
    ) as exc:
        result = ReleaseCheck([f"Cannot inspect release artifacts: {exc}"])
    if result.errors:
        sys.stderr.write("\n".join(result.errors) + "\n")
    if result.draft_identity is not None:
        sys.stdout.write(f"identity={result.draft_identity}\n")
    return int(bool(result.errors))


if __name__ == "__main__":
    raise SystemExit(main())
