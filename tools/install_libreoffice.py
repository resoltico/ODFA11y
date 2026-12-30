# SPDX-License-Identifier: AGPL-3.0-only
"""Install the pinned LibreOffice input through one platform-aware CI path."""

import argparse
import os
import subprocess
import sys
import tarfile
import tomllib
from http import HTTPStatus
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

from tools.native_download import download, verify_sha256

PINS = Path(__file__).with_name("native_versions.toml")
RELEASES = "https://download.documentfoundation.org/libreoffice/stable"
RELEASE_MIRROR = "https://ftp.osuosl.org/pub/tdf/libreoffice/stable"


def _download_linux_release(path: str, sha256: str, destination: Path) -> None:
    try:
        download(f"{RELEASES}/{path}", sha256, destination)
    except HTTPError as error:
        # The vendor redirect can select a mirror that refuses the runner.
        if (
            error.code != HTTPStatus.FORBIDDEN
            or urlsplit(error.url).hostname == urlsplit(RELEASES).hostname
        ):
            raise
        error.close()
        sys.stderr.write("LibreOffice download mirror returned HTTP 403; trying a listed mirror.\n")
        download(f"{RELEASE_MIRROR}/{path}", sha256, destination)


def _download_macos_archive(destination: Path, pins: dict[str, str]) -> None:
    version = pins["version"]
    filename = f"LibreOffice_{version}_MacOS_aarch64.dmg"
    download(f"{RELEASES}/{version}/mac/aarch64/{filename}", pins["macos_sha256"], destination)


def install(destination: Path, *, macos_archive: Path | None = None) -> Path:
    pins = tomllib.loads(PINS.read_text())["libreoffice"]
    version = pins["version"]
    if macos_archive is not None and sys.platform != "darwin":
        message = "A prefetched macOS installer requires a macOS host."
        raise ValueError(message)
    destination.mkdir(parents=True)
    if sys.platform == "linux":
        archive = destination / "libreoffice.tar.gz"
        filename = f"LibreOffice_{version}_Linux_x86-64_deb.tar.gz"
        _download_linux_release(f"{version}/deb/x86_64/{filename}", pins["linux_sha256"], archive)
        with tarfile.open(archive) as bundle:
            bundle.extractall(destination / "unpacked", filter="data")
        packages = sorted((destination / "unpacked").glob("*/DEBS/*.deb"))
        apt = ["apt-get"] if os.getuid() == 0 else ["sudo", "apt-get"]
        subprocess.run(  # noqa: S603  Fixed CI system package installation.
            [*apt, "update"], check=True, stdout=sys.stderr
        )
        subprocess.run(  # noqa: S603  Fixed CI system package installation.
            [*apt, "install", "-y", "--no-install-recommends", *(str(path) for path in packages)],
            check=True,
            stdout=sys.stderr,
        )
        return Path("/opt/libreoffice" + ".".join(version.split(".")[:2]) + "/program")
    if sys.platform == "darwin":
        if macos_archive is None:
            archive = destination / "libreoffice.dmg"
            _download_macos_archive(archive, pins)
        else:
            archive = macos_archive
            verify_sha256(archive, pins["macos_sha256"])
        mount = destination / "mount"
        subprocess.run(  # noqa: S603  Fixed CI qualification commands; no shell or document-controlled executable.
            [  # noqa: S607  Fixed CI qualification commands; no shell or document-controlled executable.
                "hdiutil",
                "attach",
                str(archive),
                "-mountpoint",
                str(mount),
                "-nobrowse",
                "-readonly",
            ],
            check=True,
            stdout=sys.stderr,
        )
        try:
            subprocess.run(  # noqa: S603  Fixed CI qualification commands; no shell or document-controlled executable.
                ["ditto", str(mount / "LibreOffice.app"), str(destination / "LibreOffice.app")],  # noqa: S607  Fixed CI qualification commands; no shell or document-controlled executable.
                check=True,
                stdout=sys.stderr,
            )
        finally:
            subprocess.run(["hdiutil", "detach", str(mount)], check=True, stdout=sys.stderr)  # noqa: S603,S607  Detach the CI-owned mount.
        return destination / "LibreOffice.app/Contents/MacOS"
    if sys.platform == "win32":
        archive = destination / "libreoffice.msi"
        filename = f"LibreOffice_{version}_Win_x86-64.msi"
        download(f"{RELEASES}/{version}/win/x86_64/{filename}", pins["windows_sha256"], archive)
        result = subprocess.run(  # noqa: S603  Fixed CI qualification commands; no shell or document-controlled executable.
            ["msiexec.exe", "/i", str(archive), "/qn", "/norestart"],  # noqa: S607  Windows system installer.
            check=False,
        )
        if result.returncode not in {0, 3010}:
            message = f"LibreOffice installation failed with exit code {result.returncode}"
            raise RuntimeError(message)
        return Path("C:/Program Files/LibreOffice/program")
    message = "The pinned LibreOffice installer supports Linux, macOS and Windows runners"
    raise ValueError(message)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--prefetch-macos", action="store_true", help="Download the pinned arm64 DMG to a file."
    )
    modes.add_argument("--macos-archive", type=Path, help="Verify and install a prefetched DMG.")
    args = parser.parse_args()
    destination = args.destination.resolve()
    if args.prefetch_macos:
        pins = tomllib.loads(PINS.read_text())["libreoffice"]
        _download_macos_archive(destination, pins)
    else:
        sys.stdout.write(str(install(destination, macos_archive=args.macos_archive)) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
