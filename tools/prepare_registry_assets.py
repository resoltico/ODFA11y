# SPDX-License-Identifier: AGPL-3.0-only
"""Acquire and verify immutable release distributions for registry workflows."""

import argparse
import hashlib
import json
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from tools.release_checksums import (
    CHECKSUM_RECEIPT_NAME,
    MAX_CHECKSUM_RECEIPT_BYTES,
    distribution_receipt,
)


def _require_immutable_release(repository: str, tag: str, names: tuple[str, ...]) -> None:
    result = subprocess.run(  # noqa: S603  Arguments select local gh without a shell.
        [  # noqa: S607  Resolve the system tool through PATH.
            "gh",
            "release",
            "view",
            tag,
            "--repo",
            repository,
            "--json",
            "isDraft,isPrerelease,isImmutable,assets",
        ],
        stdout=subprocess.PIPE,
        check=True,
    )
    release = json.loads(result.stdout)
    if (
        not isinstance(release, dict)
        or release.get("isImmutable") is not True
        or release.get("isDraft") is not False
        or release.get("isPrerelease") is not False
    ):
        message = "Expected an immutable, published stable GitHub release."
        raise ValueError(message)
    assets = release.get("assets")
    if (
        not isinstance(assets, list)
        or len(assets) != len(names)
        or any(
            not isinstance(asset, dict) or not isinstance(asset.get("name"), str)
            for asset in assets
        )
        or {asset["name"] for asset in assets} != set(names)
    ):
        message = "Release assets must be exactly the wheel, source archive and SHA256SUMS."
        raise ValueError(message)


def _download_verified(repository: str, tag: str, path: Path) -> None:
    subprocess.run(  # noqa: S603  Arguments select local gh without a shell.
        [  # noqa: S607  Resolve the system tool through PATH.
            "gh",
            "release",
            "download",
            tag,
            "--repo",
            repository,
            "--dir",
            str(path.parent),
            "--pattern",
            path.name,
        ],
        check=True,
    )
    if not stat.S_ISREG(path.lstat().st_mode):
        message = f"Expected a regular release asset: {path.name}."
        raise ValueError(message)
    subprocess.run(  # noqa: S603  Arguments select local gh without a shell.
        ["gh", "release", "verify-asset", tag, str(path), "--repo", repository],  # noqa: S607
        check=True,
    )


def _require_fresh_destination(destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        message = f"Registry distributions require a fresh directory: {destination}."
        raise ValueError(message)


def _require_distribution_receipt(receipt: Path, distributions: tuple[Path, Path]) -> None:
    digests = {}
    for artifact in distributions:
        with artifact.open("rb") as stream:
            digests[artifact.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    with receipt.open("rb") as stream:
        actual = stream.read(MAX_CHECKSUM_RECEIPT_BYTES + 1)
    if actual != distribution_receipt(digests):
        message = "Release SHA256SUMS does not match the verified wheel and source archive."
        raise ValueError(message)


def prepare_registry_assets(repository: str, tag: str, destination: Path) -> None:
    """Publish the attested and checksum-verified distribution pair in one rename."""
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag):
        message = "Expected a stable tag in vMAJOR.MINOR.PATCH form."
        raise ValueError(message)
    destination = destination.parent.resolve(strict=True) / destination.name
    _require_fresh_destination(destination)
    version = tag[1:]
    wheel = f"odfa11y-{version}-py3-none-any.whl"
    archive = f"odfa11y-{version}.tar.gz"
    _require_immutable_release(repository, tag, (wheel, archive, CHECKSUM_RECEIPT_NAME))
    with tempfile.TemporaryDirectory(prefix=".odfa11y-registry-", dir=destination.parent) as work:
        staging = Path(work)
        pair = staging / "distributions"
        pair.mkdir()
        distributions = pair / wheel, pair / archive
        receipt = staging / CHECKSUM_RECEIPT_NAME
        for path in (*distributions, receipt):
            _download_verified(repository, tag, path)
        if set(pair.iterdir()) != set(distributions):
            message = "Staged registry distributions do not match the selected release assets."
            raise ValueError(message)
        _require_distribution_receipt(receipt, distributions)
        _require_fresh_destination(destination)
        pair.rename(destination)


def main() -> int:
    """Run the read-only acquisition and report a failed promotion handoff."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", metavar="OWNER/REPO")
    parser.add_argument("tag")
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        prepare_registry_assets(args.repository, args.tag, args.destination)
    except subprocess.CalledProcessError as error:
        sys.stderr.write(f"Cannot prepare registry assets: gh release {error.cmd[2]} failed.\n")
        return error.returncode if error.returncode > 0 else 1
    except (OSError, ValueError) as error:
        sys.stderr.write(f"Cannot prepare registry assets: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
