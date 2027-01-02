# SPDX-License-Identifier: AGPL-3.0-only
"""The veraPDF installer refuses a download that is not the pinned release."""

import hashlib
import subprocess
from zipfile import ZipFile
lazy from pathlib import Path

import pytest
from lxml import etree

from tests.fixtures.paths import REPOSITORY
from tools import install_verapdf as installer
from tools.install_verapdf import configuration, release_url
from tools.native_download import verify_sha256


def test_the_release_url_groups_versions_by_series() -> None:
    assert release_url("1.30.3") == (
        "https://software.verapdf.org/releases/1.30/verapdf-greenfield-1.30.3-installer.zip"
    )


def test_a_matching_digest_is_accepted_and_any_other_is_refused(tmp_path: Path) -> None:
    archive = tmp_path / "verapdf.zip"
    archive.write_bytes(b"installer")
    verify_sha256(archive, hashlib.sha256(b"installer").hexdigest())
    verify_sha256(archive, hashlib.sha256(b"installer").hexdigest().upper())
    with pytest.raises(ValueError, match="expected"):
        verify_sha256(archive, "0" * 64)


def test_the_unattended_configuration_names_the_install_directory(tmp_path: Path) -> None:
    text = configuration(tmp_path / "verapdf")
    assert f"<installpath>{tmp_path / 'verapdf'}</installpath>" in text
    assert 'selected="true"' in text


def test_the_workflow_pins_the_release_this_tool_installs() -> None:
    workflow = (REPOSITORY / ".github/workflows/checks.yml").read_text("utf-8")
    assert "tools.install_verapdf" in workflow


def test_the_installer_preserves_paths_with_xml_metacharacters(tmp_path: Path) -> None:
    destination = tmp_path / "a&b<c>"
    root = etree.fromstring(configuration(destination).encode())
    assert root.findtext(".//installpath") == str(destination)


@pytest.mark.parametrize(("platform", "launcher"), [("linux", "verapdf"), ("win32", "verapdf.bat")])
def test_installer_initializes_the_exact_launcher_before_returning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, launcher: str
) -> None:
    version = "1.30.4"
    destination = tmp_path / "veraPDF installation"
    calls = []

    def download(_url, _digest, target):
        with ZipFile(target, "w") as archive:
            archive.writestr(installer.INSTALLER.format(version=version), b"Synthetic installer")

    def invoke(command, **kwargs):
        calls.append(command)
        assert kwargs["check"] is True
        assert kwargs["timeout"] == installer.TIMEOUT_SECONDS
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(installer.sys, "platform", platform)
    monkeypatch.setattr(installer, "download", download)
    monkeypatch.setattr(installer.subprocess, "run", invoke)
    assert installer.install(version, "0" * 64, destination) == destination.resolve()
    assert len(calls) == 2
    assert calls[0][:2] == ["java", "-jar"]
    assert calls[1] == [str(destination.resolve() / launcher), "--version"]
