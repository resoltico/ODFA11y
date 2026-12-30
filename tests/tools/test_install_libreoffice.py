# SPDX-License-Identifier: AGPL-3.0-only
"""A checked vendor input must precede native installation on every platform."""

import hashlib
import io
import subprocess
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

import pytest

from tools import install_libreoffice as installer
from tools import native_download
from tools.native_download import TIMEOUT_SECONDS


def test_bad_download_never_reaches_the_system_installer(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def reject(*args):
        message = "Pinned digest mismatch"
        raise ValueError(message)

    def invoke(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(installer.sys, "platform", "win32")
    monkeypatch.setattr(installer, "download", reject)
    monkeypatch.setattr(installer.subprocess, "run", invoke)
    with pytest.raises(ValueError, match="Pinned digest"):
        installer.install(tmp_path / "application")
    assert not calls


@pytest.mark.parametrize("status", [0, 3010, 1])
def test_windows_installer_accepts_only_success_and_reboot_success(
    tmp_path: Path, monkeypatch, status: int
) -> None:
    operations = []

    def fetch(url, digest, destination):
        assert url.startswith("https://download.documentfoundation.org/libreoffice/stable/")
        assert len(digest) == 64
        destination.write_bytes(b"Checked fixture input")
        operations.append("verified")

    def invoke(command, **kwargs):
        assert operations == ["verified"]
        assert command[0] == "msiexec.exe"
        operations.append("installed")
        return subprocess.CompletedProcess(command, status)

    monkeypatch.setattr(installer.sys, "platform", "win32")
    monkeypatch.setattr(installer, "download", fetch)
    monkeypatch.setattr(installer.subprocess, "run", invoke)
    if status in {0, 3010}:
        assert installer.install(tmp_path / "application") == Path(
            "C:/Program Files/LibreOffice/program"
        )
    else:
        with pytest.raises(RuntimeError, match="exit code 1"):
            installer.install(tmp_path / "application")
    assert operations == ["verified", "installed"]


def test_vendor_download_passes_a_finite_timeout_and_verifies_received_bytes(
    tmp_path: Path, monkeypatch
) -> None:
    content = b"Pinned vendor payload"
    observed = []

    def response(url, *, timeout):
        observed.append(timeout)
        return io.BytesIO(content)

    monkeypatch.setattr(native_download.urllib.request, "urlopen", response)
    target = tmp_path / "installer"
    native_download.download(
        "https://example.test/installer", hashlib.sha256(content).hexdigest(), target
    )
    assert observed == [TIMEOUT_SECONDS]
    assert 0 < observed[0] < float("inf")
    assert target.read_bytes() == content


@pytest.mark.parametrize("valid", [False, True])
def test_refused_libreoffice_mirror_retries_with_the_same_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid: bool
) -> None:
    path = "26.8.4/deb/x86_64/libreoffice.tar.gz"
    content = b"Pinned archive"
    calls = []

    def response(url, *, timeout):
        calls.append(url)
        assert timeout == TIMEOUT_SECONDS
        if len(calls) == 1:
            raise HTTPError(
                "https://mirror.example/installer", 403, "Forbidden", Message(), io.BytesIO()
            )
        return io.BytesIO(content if valid else b"Different archive")

    monkeypatch.setattr(native_download.urllib.request, "urlopen", response)
    target = tmp_path / "installer"
    digest = hashlib.sha256(content).hexdigest()

    if valid:
        installer._download_linux_release(path, digest, target)
        assert target.read_bytes() == content
    else:
        with pytest.raises(ValueError, match="SHA-256"):
            installer._download_linux_release(path, digest, target)
    assert calls == [f"{installer.RELEASES}/{path}", f"{installer.RELEASE_MIRROR}/{path}"]


@pytest.mark.parametrize(
    ("origin", "status"),
    [(installer.RELEASES, 403), ("https://mirror.example", 404)],
)
def test_libreoffice_download_leaves_other_responses_as_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str, status: int
) -> None:
    calls = []

    def response(url, *, timeout):
        calls.append(url)
        raise HTTPError(f"{origin}/installer", status, "Refused", Message(), io.BytesIO())

    monkeypatch.setattr(native_download.urllib.request, "urlopen", response)
    with pytest.raises(HTTPError) as caught:
        installer._download_linux_release("installer", "0" * 64, tmp_path / "installer")
    caught.value.close()
    assert caught.value.code == status
    assert calls == [f"{installer.RELEASES}/installer"]


def test_prefetched_macos_archive_is_verified_before_mounting(tmp_path: Path, monkeypatch) -> None:
    archive = tmp_path / "libreoffice.dmg"
    archive.write_bytes(b"Unverified installer fixture")
    calls = []
    monkeypatch.setattr(installer.sys, "platform", "darwin")
    monkeypatch.setattr(installer.subprocess, "run", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(ValueError, match="SHA-256"):
        installer.install(tmp_path / "application", macos_archive=archive)
    assert not calls
