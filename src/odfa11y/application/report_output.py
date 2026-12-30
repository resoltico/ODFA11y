# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare and deliver representations without conflating them with inspection."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from odfa11y.application.io_errors import FileTarget, OutputReceipt, publish_output
from odfa11y.budget import Cancelled
from odfa11y.errors import Failure, InvalidOption, IoFailure, OdfA11yError
from odfa11y.report.command import local_failure
from odfa11y.report.json import render_json
from odfa11y.report.model import Report
from odfa11y.report.sarif import SarifSources, sarif_diagnostic, sarif_log
from odfa11y.status import CommitObservation, OutcomeKind, combine_statuses

SARIF_MEDIA_TYPE = "application/sarif+json"
TOML_MEDIA_TYPE = "application/toml"


@dataclass(frozen=True, slots=True)
class ArtifactRepresentation:
    """A prepared in-memory artifact or its independently observed publication."""

    media_type: str
    failure: Failure | None = None
    output: OutputReceipt | None = None
    _payload: bytes | None = None
    _named_unpublished: bool = False

    @property
    def commit_observation(self) -> CommitObservation:
        """Distinguish named delivery from an in-memory representation."""
        if self.output is not None:
            return self.output.commit_observation
        if self._named_unpublished:
            return CommitObservation.UNPUBLISHED
        return CommitObservation.NOT_REQUESTED

    @property
    def payload(self) -> bytes | None:
        """Exact bytes for memory output. Named output is described by its receipt."""
        return self._payload

    @property
    def outcome_kind(self) -> OutcomeKind:
        """The result of preparing and delivering the artifact, independent of inspection."""
        if self.output is not None and self.output.failure is not None:
            publication = self.output.failure.outcome_kind
        else:
            publication = OutcomeKind.PASSED
        preparation = self.failure.outcome_kind if self.failure else OutcomeKind.PASSED
        return combine_statuses((preparation, publication))


@dataclass(frozen=True, slots=True)
class SarifRequest:
    """A SARIF source root, destination and optional adapter-supplied exit metadata."""

    source_root: Path
    output: FileTarget | None = None
    exit_code: Callable[[OutcomeKind], int] | None = None

    def __init__(
        self,
        source_root: str | Path,
        output: FileTarget | None = None,
        exit_code: Callable[[OutcomeKind], int] | None = None,
    ) -> None:
        """Validate delivery shape before checking a destination or inspecting inputs."""
        if not isinstance(source_root, str | Path) or not str(source_root).strip():
            message = "SARIF requires an explicit source root."
            raise InvalidOption(message)
        if output is not None and not isinstance(output, FileTarget):
            message = "SARIF named delivery requires a file target."
            raise InvalidOption(message)
        if exit_code is not None and not callable(exit_code):
            message = "SARIF exit metadata requires an adapter mapping."
            raise InvalidOption(message)
        object.__setattr__(self, "source_root", Path(source_root))
        object.__setattr__(self, "output", output)
        object.__setattr__(self, "exit_code", exit_code)


def deliver_artifact(
    payload: bytes,
    media_type: str,
    output: FileTarget | None,
    inputs: tuple[Path, ...],
    *,
    failure: Failure | None = None,
    excluded_directory: Path | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> ArtifactRepresentation:
    """Deliver one prepared artifact using the application destination policy."""
    if output is None:
        return ArtifactRepresentation(media_type, failure, _payload=payload)
    receipt = publish_output(
        output.destination,
        payload,
        media_type,
        replace=output.replace,
        recheck=lambda: output.check(inputs, excluded_directory=excluded_directory),
        checkpoint=checkpoint,
    )
    return ArtifactRepresentation(media_type, failure, output=receipt)


def withheld_sarif(request: SarifRequest, failure: Failure | None = None) -> ArtifactRepresentation:
    """Record that no SARIF was produced, retaining any named destination intent."""
    return ArtifactRepresentation(
        SARIF_MEDIA_TYPE, failure, _named_unpublished=request.output is not None
    )


def represent_sarif(
    request: SarifRequest,
    reports: tuple[Report, ...],
    sources: SarifSources | None,
    inputs: tuple[Path, ...],
    inspection: OutcomeKind,
    *,
    inspection_failure: OdfA11yError | None = None,
    excluded_directory: Path | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> ArtifactRepresentation:
    """Build findings or a diagnostic-only log. Only the adapter supplies process codes."""
    if checkpoint is not None:
        try:
            checkpoint()
        except Cancelled as error:
            return withheld_sarif(request, error.as_record())
    if inspection_failure is not None:
        return _diagnostic_sarif(
            request,
            inspection_failure,
            inspection,
            inputs,
            excluded_directory,
            representation_failure=None,
            checkpoint=checkpoint,
        )
    if sources is None:
        message = "SARIF preparation did not retain approved source identities."
        raise RuntimeError(message)
    try:
        log = sarif_log(reports, sources=sources)
        if request.exit_code is not None:
            log["runs"][0]["invocations"] = [
                {"executionSuccessful": True, "exitCode": request.exit_code(inspection)}
            ]
        payload = _encode_sarif(log)
    except (OdfA11yError, OSError, UnicodeError) as error:
        failure = (
            error
            if isinstance(error, OdfA11yError)
            else IoFailure("The SARIF representation could not be prepared.")
        )
        return _diagnostic_sarif(
            request,
            failure,
            combine_statuses((inspection, failure.outcome_kind)),
            inputs,
            excluded_directory,
            representation_failure=local_failure(failure.as_record()),
            checkpoint=checkpoint,
        )
    return deliver_artifact(
        payload,
        SARIF_MEDIA_TYPE,
        request.output,
        inputs,
        excluded_directory=excluded_directory,
        checkpoint=checkpoint,
    )


def _diagnostic_sarif(
    request: SarifRequest,
    error: OdfA11yError,
    outcome: OutcomeKind,
    inputs: tuple[Path, ...],
    excluded_directory: Path | None,
    *,
    representation_failure: Failure | None,
    checkpoint: Callable[[], None] | None,
) -> ArtifactRepresentation:
    metadata = request.exit_code(outcome) if request.exit_code is not None else None
    try:
        fallback = sarif_diagnostic(error, exit_code=metadata)
        payload = _encode_sarif(fallback)
    except OdfA11yError, OSError, UnicodeError:
        failure = IoFailure("A diagnostic-only SARIF representation could not be prepared.")
        return withheld_sarif(request, failure.as_record())
    return deliver_artifact(
        payload,
        SARIF_MEDIA_TYPE,
        request.output,
        inputs,
        failure=representation_failure,
        excluded_directory=excluded_directory,
        checkpoint=checkpoint,
    )


def _encode_sarif(log: object) -> bytes:
    return (render_json(log) + "\n").encode("utf-8")
