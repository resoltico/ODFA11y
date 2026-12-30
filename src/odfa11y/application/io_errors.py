# SPDX-License-Identifier: AGPL-3.0-only
"""Translate filesystem exceptions at application boundaries."""

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import wraps
from importlib.resources import files
from pathlib import Path
from typing import Literal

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
from odfa11y.status import OutcomeKind


def translate_io[**P, R](operation: Callable[P, R]) -> Callable[P, R]:
    """Wrap expected filesystem failures without swallowing programming errors."""

    @wraps(operation)
    def invoke(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return operation(*args, **kwargs)
        except OSError as error:
            raise IoFailure.from_oserror(error) from error

    return invoke


def check_report_destination(
    path: Path | None,
    inputs: tuple[Path, ...],
    *,
    replace: bool,
    diff_dir: Path | None = None,
) -> None:
    """Check that the requested report destination cannot overwrite an input."""
    if path is None:
        if replace:
            message = "Report replacement requires a named output."
            raise InvalidOption(message)
        return
    for source in inputs:
        require_distinct(source, path)
    if diff_dir is not None and path.resolve().is_relative_to(diff_dir.resolve()):
        message = "A report output must be separate from the difference directory."
        raise InvalidOption(message)
    require_file_destination(path, replace=replace)


def write_report(path: Path, text: str, inputs: tuple[Path, ...], *, replace: bool = False) -> None:
    """Atomically publish a finished report after rechecking input identity."""
    check_report_destination(path, inputs, replace=replace)
    payload = (text + "\n").encode("utf-8")
    publish_bytes(path, payload, replace=replace)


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
) -> OutputReceipt:
    """Publish a bounded payload and retain the commit fact across later failures."""
    try:
        publish_bytes(destination, payload, replace=replace, private=private)
    except PublicationSyncFailure as error:
        return OutputReceipt(
            str(destination), media_type, "durability-unconfirmed", error.as_record()
        )
    except CommittedOutputFailure as error:
        return OutputReceipt(
            str(destination), media_type, "committed-secondary-failure", error.as_record()
        )
    except PublicationInterruption:
        error = IoFailure("Output was committed before interruption. Verify it before retrying.")
        return OutputReceipt(
            str(destination), media_type, "committed-secondary-failure", error.as_record()
        )
    except OdfA11yError as error:
        failure = error.as_record()
        state = "refused" if failure.outcome_kind == OutcomeKind.USAGE_ERROR else "failed"
        return OutputReceipt(str(destination), media_type, state, failure)
    return OutputReceipt(str(destination), media_type, "published")


def copy_example(destination: Path) -> OutputReceipt:
    """Copy the bundled first-run Writer document to a fresh destination."""
    payload = files("odfa11y").joinpath("examples", "first-run.fodt").read_bytes()
    return publish_output(destination, payload, "application/vnd.oasis.opendocument.text-flat-xml")
