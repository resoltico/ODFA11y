# SPDX-License-Identifier: AGPL-3.0-only
"""Closed workflow configuration with explicit precedence and provenance."""

import platform
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.application.tools import Tools
from odfa11y.budget import MAX_EVIDENCE_BYTES, evidence_byte_limit
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import Failure, InvalidOption, PackageError
from odfa11y.odf import Family
from odfa11y.pdf.validation import PdfTarget
from odfa11y.status import Profile, WarningPolicy
from odfa11y.tool_timeout import Timeout

MAX_CONFIG_BYTES = 64 * 1024
type Origin = Literal["default", "config", "environment", "command-line", "python"]


class SettingState(StrEnum):
    """Whether an effective value applies and can be used as selected."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    UNQUALIFIED = "unqualified"
    QUALIFICATION_REQUIRED = "qualification-required"

    @property
    def meaning(self) -> str:
        """Name the state without interpreting its machine spelling."""
        return {
            self.ACTIVE: "Applies.",
            self.INACTIVE: "Inactive.",
            self.UNQUALIFIED: "Unqualified.",
            self.QUALIFICATION_REQUIRED: "Qualification required.",
        }[self]


class SettingReason(StrEnum):
    """Stable reason identities for settings inspection and execution."""

    PROFILE_INACTIVE = "inactive-for-profile"
    TARGET_REQUIRES_PRODUCTION = "native-pdf-target-requires-production"
    TARGET_AUDIT_ONLY = "pdf-target-audit-only"
    TARGET_STACK_REQUIRED = "native-pdf-target-requires-qualified-stack"

    @property
    def meaning(self) -> str:
        """Explain the stable reason independently of its machine identifier."""
        return {
            self.PROFILE_INACTIVE: "The setting does not apply to the selected profile.",
            self.TARGET_REQUIRES_PRODUCTION: "Native PDF/UA-2 requires the production profile.",
            self.TARGET_AUDIT_ONLY: "Audit an existing PDF for this target.",
            self.TARGET_STACK_REQUIRED: (
                "Native PDF/UA-2 requires the qualified macOS Writer stack "
                "and production validation."
            ),
        }[self]


@dataclass(frozen=True, slots=True)
class SettingApplicability:
    """Profile qualification of a resolved value before a document or tool is inspected."""

    state: SettingState
    reason_code: SettingReason | None = None
    reason: str | None = None

    @JsonProperty
    def active(self) -> bool:
        """Report whether this setting participates in the selected profile."""
        return self.state is not SettingState.INACTIVE

    def as_dict(self) -> JsonObject:
        """Serialize the setting state and its reason."""
        return record_dict(self)


class WorkflowSettingRefusal(InvalidOption):
    """An effective setting is inactive or cannot be used for native workflow."""

    def __init__(self, assessment: SettingApplicability) -> None:
        """Retain the assessment that refused the execution request."""
        self.assessment = assessment
        super().__init__(assessment.reason or "The selected workflow setting cannot be used.")

    def as_record(self) -> Failure:
        """Use the same reason identity as effective settings inspection."""
        reason = self.assessment.reason_code
        return replace(super().as_record(), code=reason.value if reason else self.code)


@dataclass(frozen=True, slots=True)
class _NativeStack:
    system: str
    machine: str
    family: Family
    office_version: str


@dataclass(frozen=True, slots=True)
class _NativeTarget:
    minimum_profile: Profile
    stack: _NativeStack | None = None


_NATIVE_TARGETS = {
    PdfTarget.UA1: _NativeTarget(Profile.PDF),
    PdfTarget.UA2: _NativeTarget(
        Profile.PRODUCTION, _NativeStack("Darwin", "arm64", Family.TEXT, "26.8.4.1")
    ),
}
_STACK_ASSESSMENT = SettingApplicability(
    SettingState.QUALIFICATION_REQUIRED,
    SettingReason.TARGET_STACK_REQUIRED,
    SettingReason.TARGET_STACK_REQUIRED.meaning,
)


def _inactive(key: str, profile: Profile, minimum: Profile) -> SettingApplicability:
    return SettingApplicability(
        SettingState.INACTIVE,
        SettingReason.PROFILE_INACTIVE,
        f"Workflow {key} is inactive for the {profile.value} profile. "
        f"This setting applies from the {minimum.value} profile.",
    )


def _native_target_applicability(profile: Profile, target: PdfTarget) -> SettingApplicability:
    if profile is Profile.SOURCE:
        return _inactive("pdf_target", profile, Profile.PDF)
    policy = _NATIVE_TARGETS.get(target)
    if policy is None:
        return SettingApplicability(
            SettingState.UNQUALIFIED,
            SettingReason.TARGET_AUDIT_ONLY,
            f"Native export is unqualified for {target.value}. "
            + SettingReason.TARGET_AUDIT_ONLY.meaning,
        )
    if profile < policy.minimum_profile:
        return SettingApplicability(
            SettingState.UNQUALIFIED,
            SettingReason.TARGET_REQUIRES_PRODUCTION,
            SettingReason.TARGET_REQUIRES_PRODUCTION.meaning,
        )
    return (
        _STACK_ASSESSMENT if policy.stack is not None else SettingApplicability(SettingState.ACTIVE)
    )


_NATIVE_TARGET_CONSTRAINTS = MappingProxyType({
    profile: MappingProxyType({
        target: _native_target_applicability(profile, target) for target in PdfTarget
    })
    for profile in Profile
})


@dataclass(frozen=True, slots=True)
class WorkflowOption:
    """Declared workflow meaning and inputs shared by each boundary."""

    id: str
    description: str
    default: object
    metavar: str | None = None
    choices: tuple[str, ...] = ()
    minimum_profile: Profile | None = None
    environment: bool = True
    profile_constraints: Mapping[Profile, Mapping[PdfTarget, SettingApplicability]] | None = None

    @property
    def flag(self) -> str:
        """Return the conventional command-line spelling."""
        return "--" + self.id.replace("_", "-")

    @property
    def profile_help(self) -> str:
        """Summarize qualified profile choices from their binding policy."""
        if self.profile_constraints is None:
            return ""
        lines = []
        for profile, targets in self.profile_constraints.items():
            qualified = []
            for target, assessment in targets.items():
                if assessment.state is SettingState.ACTIVE:
                    qualified.append(target.value)
                elif assessment.state is SettingState.QUALIFICATION_REQUIRED:
                    qualified.append(f"{target.value} (qualification required)")
            choices = ", ".join(qualified) if qualified else "no native target"
            lines.append(f"{profile.value}: {choices}.")
        return " ".join(lines)


WORKFLOW_OPTIONS = (
    WorkflowOption("profile", "Assurance profile.", Profile.PDF, choices=tuple(Profile)),
    WorkflowOption(
        "pdf_target",
        "Native PDF target.",
        PdfTarget.UA1,
        choices=tuple(_NATIVE_TARGETS),
        profile_constraints=_NATIVE_TARGET_CONSTRAINTS,
    ),
    WorkflowOption(
        "warning_policy",
        "Treatment of candidate warning findings.",
        WarningPolicy.REVIEW,
        choices=tuple(WarningPolicy),
    ),
    WorkflowOption(
        "timeout",
        "Timeout per native call.",
        Timeout.DEFAULT,
        "SECONDS",
        minimum_profile=Profile.PDF,
    ),
    WorkflowOption(
        "soffice",
        "LibreOffice executable.",
        None,
        "PROGRAM",
        minimum_profile=Profile.PDF,
        environment=False,
    ),
    WorkflowOption(
        "verapdf",
        "veraPDF executable.",
        None,
        "PROGRAM",
        minimum_profile=Profile.PRODUCTION,
        environment=False,
    ),
    WorkflowOption("wall_time", "Time budget for the operation.", None, "SECONDS"),
    WorkflowOption(
        "evidence_bytes",
        f"Byte budget for staged evidence, from 1 to {MAX_EVIDENCE_BYTES}.",
        None,
        "BYTES",
    ),
)
_DEFAULTS = {option.id: option.default for option in WORKFLOW_OPTIONS}
_ENV_SETTINGS = {option.id for option in WORKFLOW_OPTIONS if option.environment}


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
    origins: Mapping[str, Origin]
    schema_version: Literal[3] = field(default=3, init=False)

    def __post_init__(self) -> None:
        """Keep manually constructed settings subject to the same execution contract."""
        if not (
            isinstance(self.profile, Profile)
            and isinstance(self.pdf_target, PdfTarget)
            and isinstance(self.warning_policy, WarningPolicy)
        ):
            message = "Select supported workflow profile, PDF target and warning policy values."
            raise InvalidOption(message)
        if (
            not isinstance(self.origins, Mapping)
            or self.origins.keys() != _DEFAULTS.keys()
            or any(
                origin not in ("default", "config", "environment", "command-line", "python")
                for origin in self.origins.values()
            )
        ):
            message = "Workflow setting origins must cover exactly the declared options."
            raise InvalidOption(message)
        object.__setattr__(self, "origins", MappingProxyType(dict(self.origins)))
        object.__setattr__(self, "timeout", _duration(self.timeout, "timeout"))
        if self.wall_time is not None:
            object.__setattr__(self, "wall_time", _duration(self.wall_time, "wall_time"))
        object.__setattr__(self, "soffice", _path(self.soffice, None))
        object.__setattr__(self, "verapdf", _path(self.verapdf, None))
        evidence_byte_limit(self.evidence_bytes)

    @JsonProperty
    def applicability(self) -> dict[str, SettingApplicability]:
        """Qualify each inherited value independently of where it came from."""
        return {
            option.id: _applicability(option, self.profile, self.pdf_target)
            for option in WORKFLOW_OPTIONS
        }

    @property
    def execution_pdf_target(self) -> PdfTarget:
        """Source-only evidence has no selected native target."""
        return PdfTarget.UA1 if self.profile is Profile.SOURCE else self.pdf_target

    @property
    def tools(self) -> Tools:
        """Return the effective tool selection."""
        return Tools(
            self.soffice if self.profile >= Profile.PDF else None,
            self.verapdf if self.profile is Profile.PRODUCTION else None,
            self.timeout if self.profile >= Profile.PDF else None,
        )

    def as_dict(self) -> JsonObject:
        """Serialize effective workflow options without reading ambient state."""
        return record_dict(self)


@translate_io
def workflow_settings(
    *,
    config: Path | None = None,
    environment: Mapping[str, str] | None = None,
    flags: Mapping[str, object] | None = None,
    overrides: Mapping[str, object] | None = None,
) -> WorkflowSettings:
    """Resolve explicit flags or Python overrides, environment, config and defaults."""
    if flags is not None and overrides is not None:
        message = "Select command-line flags or Python overrides for this request."
        raise InvalidOption(message)
    file_values = _read_config(config) if config is not None else {}
    ambient = environment or {}
    variables = {
        key: ambient[name]
        for key in sorted(_ENV_SETTINGS)
        if (name := "ODFA11Y_" + key.upper()) in ambient
    }
    settings = _validated(_DEFAULTS)
    origins: dict[str, Origin] = dict.fromkeys(_DEFAULTS, "default")
    for source, values in (
        ("config", file_values),
        ("environment", variables),
        ("command-line", flags or {}),
        ("python", overrides or {}),
    ):
        unknown = values.keys() - _DEFAULTS.keys()
        if unknown:
            message = f"Unknown workflow setting {min(unknown)!r}."
            raise InvalidOption(message)
        supplied = {key: value for key, value in values.items() if value is not None}
        if source == "config":
            _check_config_types(supplied)
        validated = _validated({**_DEFAULTS, **supplied}, config if source == "config" else None)
        settings = replace(settings, **{key: getattr(validated, key) for key in supplied})
        origins.update(dict.fromkeys(supplied, source))
    return replace(settings, origins=origins)


def _applicability(
    option: WorkflowOption, profile: Profile, target: PdfTarget
) -> SettingApplicability:
    if option.profile_constraints is not None:
        return option.profile_constraints[profile][target]
    if option.minimum_profile is not None and profile < option.minimum_profile:
        return _inactive(option.id, profile, option.minimum_profile)
    return SettingApplicability(SettingState.ACTIVE)


def require_native_family(target: PdfTarget, family: Family) -> None:
    """Reject an unqualified document family before native tool discovery."""
    stack = _NATIVE_TARGETS[target].stack
    if stack is not None and family is not stack.family:
        raise WorkflowSettingRefusal(_STACK_ASSESSMENT)


def require_native_office_version(target: PdfTarget, version: str | None) -> None:
    """Match the resolved LibreOffice identity against the qualified stack."""
    stack = _NATIVE_TARGETS[target].stack
    if stack is not None and version != stack.office_version:
        raise WorkflowSettingRefusal(_STACK_ASSESSMENT)


def _require_native_host(target: PdfTarget) -> None:
    stack = _NATIVE_TARGETS[target].stack
    if stack is not None and (platform.system(), platform.machine()) != (
        stack.system,
        stack.machine,
    ):
        raise WorkflowSettingRefusal(_STACK_ASSESSMENT)


def execution_settings(
    settings: WorkflowSettings | None,
    *,
    profile: Profile | None,
    warning_policy: WarningPolicy | None,
    pdf_target: PdfTarget | None,
    tools: Tools | None,
    wall_time: float | None,
    evidence_bytes: int | None,
) -> WorkflowSettings:
    """Validate execution applicability once for both run and batch."""
    overrides = {
        "profile": profile,
        "warning_policy": warning_policy,
        "pdf_target": pdf_target,
        "soffice": tools.soffice if tools is not None else None,
        "verapdf": tools.verapdf if tools is not None else None,
        "timeout": tools.timeout if tools is not None and tools.timeout_supplied else None,
        "wall_time": wall_time,
        "evidence_bytes": evidence_bytes,
    }
    if settings is not None and not isinstance(settings, WorkflowSettings):
        message = "Select resolved WorkflowSettings for this request."
        raise InvalidOption(message)
    if settings is not None and any(value is not None for value in overrides.values()):
        message = "Select resolved workflow settings or explicit overrides for this request."
        raise InvalidOption(message)
    selected = settings if settings is not None else workflow_settings(overrides=overrides)
    explicit = {
        name for name, origin in selected.origins.items() if origin in {"command-line", "python"}
    }
    require_execution_options(selected, explicit)
    _require_native_host(selected.execution_pdf_target)
    return selected


def require_execution_options(settings: WorkflowSettings, explicit: set[str]) -> None:
    """Refuse explicit inactive overrides and unqualified workflow selections."""
    for name, applicability in settings.applicability.items():
        explicit_inactive = not applicability.active and name in explicit
        if explicit_inactive or applicability.state is SettingState.UNQUALIFIED:
            raise WorkflowSettingRefusal(applicability)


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
        dict.fromkeys(_DEFAULTS, "default"),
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
    message = f"Workflow {setting} requires positive finite seconds, at most {Timeout.MAX_SECONDS}."
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise InvalidOption(message)
    try:
        return float(Timeout(float(value)))
    except (OverflowError, ValueError, InvalidOption) as error:
        raise InvalidOption(message) from error


def _byte_limit(value: object) -> int | None:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        digits = value.lstrip("0") or "0"
        if len(digits) > len(str(MAX_EVIDENCE_BYTES)):
            return evidence_byte_limit(MAX_EVIDENCE_BYTES + 1)
        value = int(digits)
    return evidence_byte_limit(value)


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
