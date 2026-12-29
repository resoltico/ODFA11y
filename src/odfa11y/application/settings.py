# SPDX-License-Identifier: AGPL-3.0-only
"""Closed workflow configuration with explicit precedence and provenance."""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.application.tools import Tools
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, record_dict
from odfa11y.errors import InvalidOption, PackageError
from odfa11y.pdf.validation import PdfTarget
from odfa11y.status import Profile, WarningPolicy
from odfa11y.tool_timeout import Timeout

MAX_CONFIG_BYTES = 64 * 1024
MAX_BYTE_LIMIT_DIGITS = 16
type Origin = Literal["default", "config", "environment", "command-line"]
DEFAULTS = {
    "profile": Profile.PDF.value,
    "pdf_target": PdfTarget.UA1.value,
    "warning_policy": WarningPolicy.REVIEW.value,
    "timeout": Timeout.DEFAULT,
    "soffice": None,
    "verapdf": None,
    "wall_time": None,
    "evidence_bytes": None,
}
ENV_SETTINGS = {"profile", "pdf_target", "warning_policy", "timeout", "wall_time", "evidence_bytes"}


@dataclass(frozen=True, slots=True)
class WorkflowSettings:
    """Effective workflow values and the input precedence that selected them."""

    profile: Profile
    pdf_target: PdfTarget
    warning_policy: WarningPolicy
    timeout: float
    soffice: str | None
    verapdf: str | None
    wall_time: float | None
    evidence_bytes: int | None
    origins: dict[str, Origin]
    schema_version: Literal[1] = field(default=1, init=False)

    @property
    def tools(self) -> Tools:
        """Return the effective tool selection."""
        return Tools(self.soffice, self.verapdf, self.timeout)

    def as_dict(self) -> JsonObject:
        """Serialize effective workflow options without reading ambient state."""
        return record_dict(self)


@translate_io
def workflow_settings(
    *,
    config: Path | None = None,
    environment: Mapping[str, str] | None = None,
    flags: Mapping[str, object] | None = None,
) -> WorkflowSettings:
    """Resolve flags, supplied environment, named config file and built-in defaults."""
    file_values = _read_config(config) if config is not None else {}
    ambient = environment or {}
    variables = {
        key: ambient[name]
        for key in sorted(ENV_SETTINGS)
        if (name := "ODFA11Y_" + key.upper()) in ambient
    }
    settings = _validated(DEFAULTS)
    origins: dict[str, Origin] = dict.fromkeys(DEFAULTS, "default")
    for source, values in (
        ("config", file_values),
        ("environment", variables),
        ("command-line", flags or {}),
    ):
        unknown = values.keys() - DEFAULTS.keys()
        if unknown:
            message = f"Unknown workflow setting {min(unknown)!r}."
            raise InvalidOption(message)
        supplied = {key: value for key, value in values.items() if value is not None}
        if source == "config":
            _check_config_types(supplied)
        validated = _validated({**DEFAULTS, **supplied}, config if source == "config" else None)
        settings = replace(settings, **{key: getattr(validated, key) for key in supplied})
        origins.update(dict.fromkeys(supplied, source))
    return replace(settings, origins=origins)


def _validated(values: Mapping[str, object], config: Path | None = None) -> WorkflowSettings:
    return WorkflowSettings(
        Profile.parse(str(values["profile"])),
        _choice(PdfTarget, values["pdf_target"], "pdf_target"),
        _choice(WarningPolicy, values["warning_policy"], "warning_policy"),
        _duration(values["timeout"], "timeout"),
        _path(values["soffice"], config),
        _path(values["verapdf"], config),
        _duration(values["wall_time"], "wall_time") if values["wall_time"] is not None else None,
        _byte_limit(values["evidence_bytes"]),
        {},
    )


def _check_config_types(values: Mapping[str, object]) -> None:
    for key in ("timeout", "wall_time", "evidence_bytes"):
        if key in values and type(values[key]) not in (
            {int} if key == "evidence_bytes" else {int, float}
        ):
            message = f"Named workflow configuration requires a numeric value for {key}."
            raise InvalidOption(message)


def _read_config(path: Path) -> dict[str, object]:
    try:
        with capture_source(path, limit=MAX_CONFIG_BYTES) as captured:
            table = tomllib.loads(captured.path.read_text(encoding="utf-8"))
    except PackageError as error:
        raise InvalidOption(error.message) from error
    except (ValueError, RecursionError) as error:
        message = "Workflow configuration must be valid UTF-8 TOML."
        raise InvalidOption(message) from error
    if set(table) != {"workflow"} or not isinstance(table["workflow"], dict):
        message = "Workflow configuration requires one [workflow] table."
        raise InvalidOption(message)
    return table["workflow"]


def _choice[T: StrEnum](kind: type[T], value: object, key: str) -> T:
    try:
        return kind(str(value))
    except ValueError as error:
        message = f"Invalid choice for workflow setting {key}."
        raise InvalidOption(message) from error


def _duration(value: object, setting: str) -> float:
    message = f"Workflow {setting} requires positive finite seconds within the portable range."
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise InvalidOption(message)
    try:
        return float(Timeout(float(value)))
    except (OverflowError, ValueError, InvalidOption) as error:
        raise InvalidOption(message) from error


def _byte_limit(value: object) -> int | None:
    if value is None:
        return None
    if (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= MAX_BYTE_LIMIT_DIGITS
    ):
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        message = "Workflow evidence_bytes requires a positive integer."
        raise InvalidOption(message)
    return value


def _path(value: object, config: Path | None) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, (str, Path))
        or not str(value).strip()
        or "\x00" in str(value)
        or "://" in str(value)
    ):
        message = "An executable setting must be a nonempty local path or command name."
        raise InvalidOption(message)
    if config is not None:
        return str(config.absolute().parent / Path(value))
    return str(value.absolute()) if isinstance(value, Path) else value
