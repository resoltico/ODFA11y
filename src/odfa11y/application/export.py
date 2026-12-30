# SPDX-License-Identifier: AGPL-3.0-only
"""Capture an original document and explicitly publish its guarded native export."""

import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.application.native import NativeTools
from odfa11y.application.tools import Tools
from odfa11y.audit.export import acquire_export, native_export_settings
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import Failure, IoFailure
from odfa11y.odf import OdfDocument
from odfa11y.progress import ProgressObserver, Step, step
from odfa11y.publish import (
    CommittedOutputFailure,
    PublicationCleanupFailure,
    PublicationInterruption,
    require_distinct,
    require_file_destination,
)
from odfa11y.status import OutcomeKind


def export_document(
    source: str | Path,
    destination: str | Path,
    tools: Tools | None = None,
    *,
    replace: bool = False,
    on_progress: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> Path:
    """Capture and parse once, resolve LibreOffice once, and publish with explicit replacement."""
    source, destination = Path(source), Path(destination)
    if checkpoint is not None:
        checkpoint()
    operations = (native_tools or NativeTools()).bind(checkpoint)
    committed = False
    try:
        require_distinct(source, destination)
        require_file_destination(destination, replace=replace)
        with (
            capture_source(source, checkpoint=checkpoint) as captured,
            tempfile.TemporaryDirectory(prefix="odfa11y-export-") as scratch,
        ):
            document = OdfDocument.open(captured.path)
            resolved = (tools or Tools()).resolve(libreoffice=True, native_tools=operations)
            office = resolved.libreoffice
            if office is None:
                message = "Export preparation did not resolve LibreOffice"
                raise ValueError(message)
            settings = native_export_settings(
                document, office, resolved.timeout, captured_identity=True
            )
            staged = Path(scratch) / "export.pdf"
            with step(on_progress, Step.EXPORT_PDF):
                artifact = acquire_export(
                    operations.export, captured.path, staged, settings, checkpoint=checkpoint
                )
                if checkpoint is not None:
                    checkpoint()
                artifact.publish(destination, replace=replace, checkpoint=checkpoint)
                committed = True
    except KeyboardInterrupt as error:
        if committed:
            raise PublicationInterruption(destination) from error
        raise
    except OSError as error:
        if committed:
            raise PublicationCleanupFailure(destination, error) from error
        raise IoFailure.from_oserror(error) from error
    else:
        return destination


@dataclass(frozen=True, slots=True)
class ExportResult:
    """The published PDF path and effective export status."""

    schema_version: Literal[3] = field(default=3, init=False)

    _output: Path
    failure: Failure | None = None

    @property
    def output(self) -> Path:
        """Return the published path for a subsequent application operation."""
        return self._output

    @JsonProperty
    def output_name(self) -> str:
        """Return the published filename without exposing its parent directories."""
        return self._output.name

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Return the completed export's effective status."""
        return self.failure.outcome_kind if self.failure is not None else OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the use case's result contract."""
        return record_dict(self)


@translate_io
def export(
    source: str | Path,
    destination: str | Path,
    *,
    tools: Tools | None = None,
    replace: bool = False,
    observer: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> ExportResult:
    """Publish a guarded native export with caller-selected tools."""
    path = Path(destination)
    try:
        export_document(
            source,
            path,
            tools or Tools(),
            replace=replace,
            on_progress=observer,
            native_tools=native_tools,
            checkpoint=checkpoint,
        )
    except CommittedOutputFailure as error:
        if error.destination != path:
            raise
        return ExportResult(path, error.as_record())
    except PublicationInterruption as error:
        if error.destination != path:
            raise
        return ExportResult(
            path, Failure("export-interrupted", str(error), OutcomeKind.EXECUTION_FAILURE)
        )
    return ExportResult(path)
