# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed inspection of exact GitHub release state and preserved asset bytes."""

import argparse
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from odfa11y.errors import PackageError
from tools.github_api import query_json
from tools.release_artifacts import DraftBundle, read_draft_bundle


def _records(repository: str, endpoint: str) -> list[dict[str, object]]:
    pages = query_json(repository, endpoint, paginate=True)
    if (
        not isinstance(pages, list)
        or not pages
        or any(not isinstance(page, list) for page in pages)
    ):
        msg = "GitHub query did not return a complete paginated list"
        raise ValueError(msg)
    records = [entry for page in pages for entry in page]
    if any(not isinstance(entry, dict) for entry in records):
        msg = "GitHub query returned malformed records"
        raise ValueError(msg)
    return cast("list[dict[str, object]]", records)


def release_for_tag(repository: str, tag: str) -> dict[str, object] | None:
    """Require a successful release inventory, including authenticated draft records.

    Returns
    -------
    dict[str, object] | None
        The sole matching release, or verified absence.

    Raises
    ------
    ValueError
        Records are malformed or multiple releases use the same tag.

    """
    releases = _records(repository, "releases?per_page=100")
    if any(
        not isinstance(r.get("tag_name"), str) or not isinstance(r.get("draft"), bool)
        for r in releases
    ):
        msg = "GitHub returned malformed release identity"
        raise ValueError(msg)
    found = [r for r in releases if r["tag_name"] == tag]
    if len(found) > 1:
        msg = "Multiple releases use the requested tag"
        raise ValueError(msg)
    return found[0] if found else None


def _tag_reference(repository: str, tag: str) -> dict[str, object] | None:
    refs = _records(repository, f"git/matching-refs/tags/{tag}")
    if any(
        not isinstance(r.get("ref"), str) or not isinstance(r.get("object"), dict) for r in refs
    ):
        msg = "GitHub returned malformed tag identity"
        raise ValueError(msg)
    exact = [r for r in refs if r["ref"] == "refs/tags/" + tag]
    if len(exact) > 1:
        msg = "Multiple exact tag references returned"
        raise ValueError(msg)
    return exact[0] if exact else None


def require_absent(repository: str, tag: str) -> None:
    """Abort on existing tags/releases or unsuccessful state queries.

    Raises
    ------
    ValueError
        A tag or draft/published release already exists.

    """
    reference = _tag_reference(repository, tag)
    release = release_for_tag(repository, tag)
    if reference is not None or release is not None:
        msg = f"Tag or release {tag} already exists; correction requires explicit draft handling"
        raise ValueError(msg)


@dataclass(frozen=True)
class ReleaseExpectation:
    """Preserved release inputs that state queries and downloads must match."""

    target: str
    bundle: DraftBundle


def verify_release(repository: str, expected: ReleaseExpectation, *, draft: bool) -> None:
    """Inspect exact release state, notes, asset inventory and downloaded bytes.

    Raises
    ------
    ValueError
        State, target, notes, asset bytes or publication tag differs from tested inputs.

    """
    tag = expected.bundle.tag
    release = release_for_tag(repository, tag)
    if release is None or release["draft"] != draft:
        msg = "Release is absent or has the wrong publication state"
        raise ValueError(msg)
    if (
        release.get("target_commitish") != expected.target
        or release.get("body") != expected.bundle.notes
    ):
        msg = "Release target or exact changelog notes differs from tested inputs"
        raise ValueError(msg)
    assets = release.get("assets")
    if not isinstance(assets, list) or any(not isinstance(a, dict) for a in assets):
        msg = "Release asset inventory is malformed"
        raise ValueError(msg)
    if any(not isinstance(a.get("name"), str) for a in assets):
        msg = "Release asset name is malformed"
        raise ValueError(msg)
    expected_assets = expected.bundle.assets
    names = [a.get("name") for a in assets]
    if len(names) != len(set(names)) or set(names) != expected_assets.keys():
        msg = "Release asset names differ from preserved tested artifacts"
        raise ValueError(msg)
    for asset in assets:
        identity = asset.get("id")
        if type(identity) is not int or asset.get("size") != len(expected_assets[asset["name"]]):
            msg = "Release asset identity or size is malformed"
            raise ValueError(msg)
        response = subprocess.run(  # noqa: S603  Arguments select a local tool without a shell.
            [  # noqa: S607  System tool is resolved through PATH.
                "gh",
                "api",
                f"repos/{repository}/releases/assets/{identity}",
                "-H",
                "Accept: application/octet-stream",
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        if response.stdout != expected_assets[asset["name"]]:
            msg = "Downloaded release asset differs from preserved tested bytes"
            raise ValueError(msg)
    _verify_tag(repository, tag, expected.target, draft=draft)


def _verify_tag(repository: str, tag: str, target: str, *, draft: bool) -> None:
    reference = _tag_reference(repository, tag)
    if draft:
        if reference is not None:
            msg = "Draft tag already exists; uniqueness/publication identity is unestablished"
            raise ValueError(msg)
        return
    if reference is None:
        msg = "Published release has no tag"
        raise ValueError(msg)
    obj = cast("dict[str, object]", reference["object"])
    for _ in range(8):
        if obj.get("type") == "commit" and obj.get("sha") == target:
            return
        if obj.get("type") != "tag" or not isinstance(obj.get("sha"), str):
            break
        record = query_json(repository, "git/tags/" + cast("str", obj["sha"]))
        if not isinstance(record, dict) or not isinstance(record.get("object"), dict):
            break
        obj = cast("dict[str, object]", record["object"])
    msg = "Published tag does not peel to the tested commit"
    raise ValueError(msg)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    preflight = modes.add_parser(
        "preflight", help="Check a local bundle and list its member names."
    )
    preflight.add_argument("--bundle", type=Path, required=True)
    preflight.add_argument("--tag", required=True)
    preflight.add_argument("--expect-identity", required=True)
    for mode in ("absent", "draft", "published"):
        command = modes.add_parser(mode)
        command.add_argument("repository")
        command.add_argument("tag")
        if mode != "absent":
            command.add_argument("--target", required=True)
        command.add_argument("--bundle", type=Path, required=True)
        command.add_argument("--expect-identity", required=True)
    return parser


def main() -> int:
    """Check a local bundle or inspect GitHub release state without writes."""
    args = _parser().parse_args()
    try:
        bundle = read_draft_bundle(
            args.bundle, tag=args.tag, expected_identity=args.expect_identity
        )
    except (OSError, PackageError, ValueError) as error:
        sys.stderr.write(f"Release bundle validation failed: {error}\n")
        return 1
    if args.mode == "preflight":
        sys.stdout.write("".join(f"{key}={name}\n" for key, name in bundle.members.items()))
        return 0
    try:
        if args.mode == "absent":
            require_absent(args.repository, bundle.tag)
        else:
            expectation = ReleaseExpectation(args.target, bundle)
            verify_release(args.repository, expectation, draft=args.mode == "draft")
    except OSError, ValueError, subprocess.SubprocessError:
        sys.stderr.write(
            "Release state inspection failed; absence or artifact identity was not established.\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
