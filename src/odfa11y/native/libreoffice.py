# SPDX-License-Identifier: AGPL-3.0-only
"""Export ODF documents to PDF/UA through LibreOffice."""

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from odfa11y.errors import OutputOccupied, Remedy, RemedyAction, ToolFailure, ToolUnavailable
from odfa11y.native.process import (
    Checkpoint,
    bind_runner,
    find_executable,
    identify_running_or_by_file,
    run_bounded,
)
from odfa11y.native.tools import LibreOffice
from odfa11y.publish import publish_file
from odfa11y.tool_identity import ToolIdentity
from odfa11y.tool_timeout import Timeout

MINIMUM_LIBREOFFICE_VERSION = (26, 8)
EXPORT_COPY_CHUNK_BYTES = 64 * 1024

EXPORT_OPTIONS: dict[str, dict[str, str]] = {
    "PDFUACompliance": {"type": "boolean", "value": "true"},
    "UseTaggedPDF": {"type": "boolean", "value": "true"},
    "DisplayPDFDocumentTitle": {"type": "boolean", "value": "true"},
    "ExportBookmarks": {"type": "boolean", "value": "true"},
    "EnableTextAccessForAccessibilityTools": {"type": "boolean", "value": "true"},
}


def pdf_export_options(*, pdf2: bool = False) -> dict[str, dict[str, str]]:
    if not pdf2:
        return EXPORT_OPTIONS
    return {
        **EXPORT_OPTIONS,
        "SelectPdfVersion": {"type": "long", "value": "20"},
        "ExportBookmarks": {"type": "boolean", "value": "false"},
    }


def find_soffice(
    requested: str | Path | None = None, *, checkpoint: Checkpoint | None = None
) -> str:
    """Locate LibreOffice; preparation identifies and checks the selected executable.

    Returns
    -------
    str
        The executable path.

    Raises
    ------
    ToolUnavailable
        No executable was found for the requested or default selection.

    """
    return find_executable(requested, ("soffice", "libreoffice"), checkpoint=checkpoint)


def require_supported_version(identity: ToolIdentity) -> None:
    """Require a known LibreOffice version at or above the supported minimum."""
    version = identity.version
    minimum = ".".join(str(part) for part in MINIMUM_LIBREOFFICE_VERSION)
    if version == "unknown":
        msg = "The selected LibreOffice version could not be established by the version probe."
    elif tuple(int(part) for part in version.split(".")) < MINIMUM_LIBREOFFICE_VERSION:
        msg = f"LibreOffice {version} is unsupported; install LibreOffice {minimum} or newer."
    else:
        return
    raise ToolUnavailable(msg, remedy=Remedy(RemedyAction.INSTALL_TOOL, "LibreOffice"))


def identify_soffice(
    executable: str,
    *,
    timeout: float = Timeout.DEFAULT,
    env: Mapping[str, str] | None = None,
    checkpoint: Checkpoint | None = None,
) -> ToolIdentity:
    """Report LibreOffice's version.

    ``soffice --version`` never returns on Windows, so there the file's product version is read.

    Returns
    -------
    ToolIdentity
        The name and version, or ``unknown`` when it cannot be read.

    """
    return identify_running_or_by_file(
        "LibreOffice",
        executable,
        ("--version",),
        timeout=timeout,
        env=env,
        checkpoint=checkpoint,
    )


@dataclass(frozen=True, slots=True)
class ExportSettings:
    """How LibreOffice exports: the family's PDF filter, the tool, the time limit, the profile.

    A temporary LibreOffice profile is used unless ``profile_dir`` is given; the caller
    then owns that directory, so several exports can share one profile sequentially.
    """

    pdf_filter: str
    office: LibreOffice
    timeout: int | float = Timeout.DEFAULT
    profile_dir: str | Path | None = None
    pdf2: bool = False

    def __post_init__(self) -> None:
        """Reject an invalid duration before native work or output creation."""
        object.__setattr__(self, "timeout", Timeout(self.timeout))


@dataclass(frozen=True, slots=True)
class NativeConversion:
    """Successful native file transport with bounded diagnostic output."""

    stdout: str
    stderr: str


def export_pdfua(
    source: str | Path,
    destination_pdf: str | Path,
    settings: ExportSettings,
    *,
    checkpoint: Checkpoint | None = None,
) -> NativeConversion:
    """Run LibreOffice with the fixed PDF/UA options into the supplied file slot.

    This is the raw application boundary and does not perform ODF resource preflight.
    Guarded ``export_document``/``compare_documents`` and the pipeline own that policy;
    direct raw-boundary library callers
    must establish their resource contract and isolate native processing themselves.

    Returns
    -------
    NativeConversion
        Diagnostic output from the successful native file operation.

    Raises
    ------
    OutputOccupied
        The destination is the source document.
    ToolFailure
        LibreOffice fails, times out, or returns without producing a PDF.

    """
    if checkpoint is not None:
        checkpoint()
    Timeout(settings.timeout)
    source = Path(source).resolve()
    destination = Path(destination_pdf).absolute()
    if source == destination.resolve():
        msg = f"Destination must differ from the source: {destination.name}"
        raise OutputOccupied(msg)
    executable = settings.office.executable
    options = f"pdf:{settings.pdf_filter}:" + json.dumps(
        pdf_export_options(pdf2=settings.pdf2), separators=(",", ":")
    )
    with (
        tempfile.TemporaryDirectory(prefix="odfa11y-lo-profile-") as temporary_profile,
        tempfile.TemporaryDirectory(prefix="odfa11y-pdf-export-") as out_dir,
    ):
        profile = (
            Path(settings.profile_dir)
            if settings.profile_dir is not None
            else Path(temporary_profile)
        )
        command = [
            executable,
            f"-env:UserInstallation={profile.resolve().as_uri()}",
            "--headless",
            "--nologo",
            "--nodefault",
            "--nolockcheck",
            "--nofirststartwizard",
            "--convert-to",
            options,
            "--outdir",
            out_dir,
            str(source),
        ]
        locale = settings.office.locale
        environment = locale.child_environment() if locale else os.environ.copy()
        if os.name == "posix":
            cache = Path(temporary_profile) / "cache"
            cache.mkdir(mode=0o700)
            environment["XDG_CACHE_HOME"] = str(cache.resolve())
        try:
            runner = bind_runner(run_bounded, checkpoint)
            completed = runner(command, timeout=settings.timeout, env=environment)
        except subprocess.TimeoutExpired as exc:
            msg = f"LibreOffice PDF/UA export timed out after {settings.timeout} s"
            raise ToolFailure(msg) from exc
        produced = Path(out_dir) / f"{source.stem}.pdf"
        if completed.returncode != 0:
            msg = f"LibreOffice PDF/UA export failed (exit status {completed.returncode})."
            raise ToolFailure(
                msg, details=f"stdout: {completed.stdout}\nstderr: {completed.stderr}"
            )
        if not produced.is_file(follow_symlinks=False):
            message = "LibreOffice did not produce the expected regular PDF file."
            raise ToolFailure(
                message,
                details=f"stdout: {completed.stdout}\nstderr: {completed.stderr}",
            )
        _publish(produced, destination, checkpoint)
    return NativeConversion(completed.stdout, completed.stderr)


def _publish(produced: Path, destination: Path, checkpoint: Checkpoint | None) -> None:
    def write(stream: BinaryIO) -> None:
        with produced.open("rb") as source:
            if checkpoint is None:
                shutil.copyfileobj(source, stream)
                return
            while chunk := source.read(EXPORT_COPY_CHUNK_BYTES):
                checkpoint()
                stream.write(chunk)

    publish_file(destination, write, replace=True, recheck=checkpoint)
