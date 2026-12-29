# SPDX-License-Identifier: AGPL-3.0-only
"""Translate filesystem exceptions at application boundaries."""

from collections.abc import Callable
from functools import wraps
from pathlib import Path

from odfa11y.errors import InvalidOption, IoFailure
from odfa11y.publish import publish_bytes, require_distinct, require_file_destination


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
