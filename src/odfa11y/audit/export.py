# SPDX-License-Identifier: AGPL-3.0-only
"""Guard document-family native export before entering the application boundary."""

import hashlib
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
lazy from typing import BinaryIO

from odfa11y.capture import capture_source, source_digest
from odfa11y.errors import DocumentRefusal, OdfA11yError, ToolFailure
from odfa11y.families import require_spec
from odfa11y.families.spec import Unsupported
from odfa11y.native.libreoffice import ExportSettings, NativeConversion
from odfa11y.native.tools import LibreOffice
from odfa11y.odf import OdfDocument, Use
from odfa11y.odf.export_context import require_native_context
from odfa11y.pdf.reading import require_readable_pdf
from odfa11y.publish import publish_file
from odfa11y.tool_timeout import Timeout

type Exporter = Callable[[Path, Path, ExportSettings], NativeConversion]


@dataclass(frozen=True, slots=True)
class AdmittedPdf:
    """A bounded readable PDF in invocation-owned storage."""

    path: Path
    sha256: str

    def require_unchanged(self) -> None:
        if source_digest(self.path) != self.sha256:
            message = "The admitted PDF changed during the operation."
            raise ToolFailure(message)

    def publish(
        self,
        target: Path,
        *,
        replace: bool = False,
        checkpoint: Callable[[], None] | None = None,
    ) -> Path:
        def copy(stream: BinaryIO) -> None:
            digest = hashlib.sha256()
            with self.path.open("rb") as source:
                while chunk := source.read(64 * 1024):
                    stream.write(chunk)
                    digest.update(chunk)
                    if checkpoint is not None:
                        checkpoint()
            if digest.hexdigest() != self.sha256:
                message = "The admitted PDF changed before publication."
                raise ToolFailure(message)

        return publish_file(target, copy, replace=replace, checkpoint=checkpoint)


def acquire_export(
    export: Exporter,
    source: Path,
    target: Path,
    settings: ExportSettings,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> AdmittedPdf:
    """Admit only the PDF written to the invocation-owned slot, including injected exports."""
    with tempfile.TemporaryDirectory(prefix="native-output-", dir=target.parent) as directory:
        expected = Path(directory) / target.name
        export(source, expected, settings)
        if not expected.is_file(follow_symlinks=False):
            message = "LibreOffice did not produce the expected regular PDF file."
            raise ToolFailure(message)
        with capture_source(expected, directory=target.parent, checkpoint=checkpoint) as snapshot:
            try:
                require_readable_pdf(snapshot.path)
            except OdfA11yError as error:
                message = f"LibreOffice export failed. {error.message}"
                raise ToolFailure(message, details=error.details) from error
            snapshot.path.rename(target)
            return AdmittedPdf(target, snapshot.digest)


def native_export_settings(
    document: OdfDocument,
    office: LibreOffice,
    timeout: float,
    profile_dir: str | Path | None = None,
    *,
    captured_identity: bool = False,
) -> ExportSettings:
    """Select the family's filter and establish its native resource contract.

    Returns
    -------
    ExportSettings
        Settings for the guarded document and the caller-owned optional profile.

    Raises
    ------
    DocumentRefusal
        The family has no native PDF export.

    """
    timeout = Timeout(timeout)
    document.require(Use.EXPORT)
    capability = require_spec(document.kind).export
    if isinstance(capability, Unsupported):
        raise DocumentRefusal(capability.reason)
    require_native_context(document, captured_identity=captured_identity)
    return ExportSettings(capability.filter, office, timeout, profile_dir)
