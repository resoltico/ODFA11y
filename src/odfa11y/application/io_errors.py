# SPDX-License-Identifier: AGPL-3.0-only
"""Guard named output and preserve commit facts across filesystem failures."""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import wraps
from importlib.resources import files
from pathlib import Path
from typing import Literal

from odfa11y.budget import Cancelled
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import Failure, InvalidOption, IoFailure, OdfA11yError
from odfa11y.publish import (
    CommittedOutputFailure,
    PublicationInterruption,
    PublicationSyncFailure,
    publish_bytes,
    require_distinct,
    require_file_destination,
)
from odfa11y.report.command import local_failure
from odfa11y.status import CommitObservation, OutcomeKind


def translate_io[**P, R](operation: Callable[P, R]) -> Callable[P, R]:
    """Wrap expected filesystem failures without swallowing programming errors."""

    @wraps(operation)
    def invoke(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return operation(*args, **kwargs)
        except OSError as error:
            raise IoFailure.from_oserror(error) from error

    return invoke


@dataclass(frozen=True, slots=True)
class FileTarget:
    """A named regular file with explicit permission for replacement."""

    destination: Path
    replace: bool = False

    def __init__(self, destination: str | Path, replace: bool = False) -> None:
        """Validate the request and normalize its path."""
        if type(replace) is not bool:
            message = "Select whether an existing regular file may be replaced."
            raise InvalidOption(message)
        object.__setattr__(self, "destination", Path(destination))
        object.__setattr__(self, "replace", replace)

    def check(
        self, inputs: tuple[Path, ...] = (), *, excluded_directory: Path | None = None
    ) -> None:
        """Check source identity and occupancy before work and just before publication."""
        for source in inputs:
            require_distinct(source, self.destination)
        if excluded_directory is not None and self.destination.resolve().is_relative_to(
            excluded_directory.resolve()
        ):
            message = "A report output must be separate from the difference directory."
            raise InvalidOption(message)
        require_file_destination(self.destination, replace=self.replace, allow_replacement=True)


@dataclass(frozen=True, slots=True)
class OutputReceipt:
    """Evidence of a named output and the observed publication state."""

    destination: str
    media_type: str
    state: Literal[
        "published", "durability-unconfirmed", "committed-secondary-failure", "refused", "failed"
    ]
    failure: Failure | None = None
    schema_version: Literal[1] = field(default=1, init=False)

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Return the observed outcome of the output request."""
        return self.failure.outcome_kind if self.failure else OutcomeKind.PASSED

    @property
    def media_label(self) -> str:
        """Name the delivered artifact independently of its MIME spelling."""
        return {
            "application/sarif+json": "SARIF report",
            "application/toml": "Plan",
            "application/json": "JSON record",
            "application/vnd.oasis.opendocument.text-flat-xml": "OpenDocument text",
            "inode/directory": "Difference images",
        }.get(self.media_type, "Output")

    @property
    def published(self) -> bool:
        """Whether the destination became visible before the operation returned."""
        return self.state in {"published", "durability-unconfirmed", "committed-secondary-failure"}

    @property
    def commit_observation(self) -> CommitObservation:
        """Project the visibility fact independently of durability."""
        return CommitObservation.COMMITTED if self.published else CommitObservation.UNPUBLISHED

    def as_dict(self) -> JsonObject:
        """Serialize the named output and its commit facts."""
        return record_dict(self)


def publish_output(
    destination: Path,
    payload: bytes,
    media_type: str,
    *,
    replace: bool = False,
    private: bool = False,
    recheck: Callable[[], None] | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> OutputReceipt:
    """Publish a bounded payload and retain the commit fact across later failures."""

    def commit() -> None:
        if checkpoint is not None:
            checkpoint()
        publish_bytes(
            destination,
            payload,
            replace=replace,
            private=private,
            recheck=recheck,
            checkpoint=checkpoint,
        )

    return observe_publication(destination, media_type, commit)


def observe_publication(
    destination: Path, media_type: str, operation: Callable[[], object]
) -> OutputReceipt:
    """Derive a publication receipt across expected file or directory failures."""
    try:
        operation()
    except PublicationSyncFailure as error:
        return OutputReceipt(
            str(destination), media_type, "durability-unconfirmed", local_failure(error.as_record())
        )
    except CommittedOutputFailure as error:
        return OutputReceipt(
            str(destination),
            media_type,
            "committed-secondary-failure",
            local_failure(error.as_record()),
        )
    except PublicationInterruption:
        error = IoFailure("Output was committed before interruption. Verify it before retrying.")
        return OutputReceipt(
            str(destination),
            media_type,
            "committed-secondary-failure",
            local_failure(error.as_record()),
        )
    except Cancelled as error:
        return OutputReceipt(str(destination), media_type, "failed", error.as_record())
    except (OdfA11yError, OSError) as exc:
        error = IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
        failure = local_failure(error.as_record())
        state = "refused" if failure.outcome_kind == OutcomeKind.USAGE_ERROR else "failed"
        return OutputReceipt(str(destination), media_type, state, failure)
    return OutputReceipt(str(destination), media_type, "published")


def copy_example(
    destination: Path, *, checkpoint: Callable[[], None] | None = None
) -> OutputReceipt:
    """Copy the bundled first-run Writer document to a fresh destination."""
    if checkpoint is not None:
        checkpoint()
    payload = files("odfa11y").joinpath("examples", "first-run.fodt").read_bytes()
    return publish_output(
        destination,
        payload,
        "application/vnd.oasis.opendocument.text-flat-xml",
        checkpoint=checkpoint,
    )
