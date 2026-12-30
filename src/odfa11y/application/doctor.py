# SPDX-License-Identifier: AGPL-3.0-only
"""Environment inspection and doctor-only native capability measurement."""

import os
import platform
import shutil
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import Literal

import PIL
import pypdf
import pypdfium2
from lxml import etree

from odfa11y.application.native import NativeTools
from odfa11y.application.tools import Tools, executable_digest
from odfa11y.audit.export import acquire_export
from odfa11y.audit.validation import validate_pdfua
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import Failure, IoFailure, OdfA11yError, ToolUnavailable
from odfa11y.families import REGISTRY
from odfa11y.families import probes as probe_operations
from odfa11y.families.probes import CapabilityResult, CapabilityStatus
from odfa11y.native.libreoffice import ExportSettings, require_supported_version
from odfa11y.native.process import identify
from odfa11y.native.tools import LibreOffice, NativeLocale, Toolchain
from odfa11y.odf import SUPPORTED_VERSIONS, provenance
from odfa11y.progress import ProgressObserver
from odfa11y.status import OutcomeKind, failure_status
from odfa11y.tool_identity import ToolIdentity
from odfa11y.version import __version__


@dataclass(frozen=True, slots=True)
class UnavailableTool:
    """Operations blocked by one missing tool in this observed environment."""

    tool: Literal["LibreOffice", "veraPDF"]
    blocks: tuple[str, ...]
    selection: Literal["soffice", "verapdf"]


@dataclass(frozen=True, slots=True)
class ObservedExecutable:
    """Safe diagnostic spelling and observable launcher bytes."""

    name: str
    launcher: str
    launcher_sha256: str | None
    path_shadowed: bool


@dataclass(frozen=True, slots=True)
class DoctorResult:
    """Tool/dependency identities and measured capabilities for one environment."""

    odfa11y: str
    python: str
    platform: str
    libraries: dict[str, str]
    schema_versions: tuple[str, ...]
    toolchain: Toolchain
    capabilities: tuple[CapabilityResult, ...]
    package_version: str | None = None
    schema_provenance: dict[str, str] = field(default_factory=dict)
    executables: tuple[ObservedExecutable, ...] = ()
    java: ToolIdentity | None = None
    schema_version: Literal[2] = field(default=2, init=False)
    _error: OdfA11yError | None = field(default=None, repr=False)

    @JsonProperty
    def unavailable(self) -> tuple[UnavailableTool, ...]:
        """Explain the use cases that need identities not established by doctor."""
        missing = []
        office = self.toolchain.libreoffice
        usable = office is not None
        if office is not None:
            try:
                require_supported_version(office)
            except ToolUnavailable:
                usable = False
        if not usable:
            missing.append(
                UnavailableTool(
                    "LibreOffice",
                    (
                        "Native PDF export",
                        "ODF comparison",
                        "PDF and production runs",
                    ),
                    "soffice",
                )
            )
        if self.toolchain.verapdf is None:
            missing.append(
                UnavailableTool(
                    "veraPDF", ("Production runs", "Independent PDF validation"), "verapdf"
                )
            )
        return tuple(missing)

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Return the environment inspection execution status."""
        return failure_status(self.error) if self.error else OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the typed environment record."""
        return record_dict(self)

    @property
    def error(self) -> OdfA11yError | None:
        """Return the controlled error retained with the observations."""
        return self._error

    @JsonProperty
    def failure(self) -> Failure | None:
        """Project the controlled error without interpreting presentation text."""
        return self._error.as_record() if self._error is not None else None


def doctor(
    *,
    tools: Tools | None = None,
    observer: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> DoctorResult:
    """Report dependency identities and every declared experiment without gating document runs."""
    if checkpoint is not None:
        checkpoint()
    selection = tools or Tools()
    operations = (native_tools or NativeTools()).bind(checkpoint)
    locale = NativeLocale.capture()
    office = validator = None
    first_error = None
    try:
        executable = operations.locate(selection.soffice)
        identity = operations.identify(
            executable, timeout=selection.timeout, env=locale.child_environment()
        )
        office = LibreOffice(executable, identity, locale)
        require_supported_version(identity)
    except OdfA11yError as error:
        first_error = error
    except OSError as error:
        first_error = IoFailure.from_oserror(error)
    with suppress(OdfA11yError, OSError):
        validator = selection.resolve(verapdf=True, native_tools=operations, locale=locale).verapdf
    office_error = first_error
    results = []
    for family in REGISTRY.values():
        for probe in family.probes:
            if checkpoint is not None:
                checkpoint()
            if office is None or office_error is not None:
                results.append(
                    CapabilityResult.for_probe(
                        probe,
                        CapabilityStatus.NOT_TESTED,
                        office.identity if office else None,
                        office_error.message if office_error else "LibreOffice unavailable",
                    )
                )
            elif probe.requires_validator and validator is None:
                results.append(
                    CapabilityResult.for_probe(
                        probe, CapabilityStatus.NOT_TESTED, office.identity, "veraPDF unavailable"
                    )
                )
            else:
                execution = probe_operations.measure_probe(
                    probe,
                    office.identity,
                    ExportSettings(probe.export_filter, office, selection.timeout),
                    observer=observer,
                    verapdf=validator,
                    export=partial(acquire_export, operations.export, checkpoint=checkpoint),
                    validate=partial(validate_pdfua, validator=operations.validate),
                )
                results.append(execution.result)
                first_error = first_error or execution.error
    java = (
        _java(checkpoint)
        if validator is not None and executable_digest(validator.executable, checkpoint=checkpoint)
        else None
    )
    executable_facts = tuple(
        _observe(identity.name, path, command, checkpoint)
        for instance, command in ((office, "soffice"), (validator, "verapdf"))
        if instance is not None
        for path, identity in ((instance.executable, instance.identity),)
    )
    return DoctorResult(
        __version__,
        sys.version.split()[0],
        platform.platform(),
        {
            "lxml": etree.__version__,
            "pypdf": pypdf.__version__,
            "pypdfium2": pypdfium2.version.PYPDFIUM_INFO.version,
            "pillow": PIL.__version__,
        },
        tuple(SUPPORTED_VERSIONS),
        Toolchain(office.identity if office else None, validator.identity if validator else None),
        tuple(results),
        package_version=version("odfa11y"),
        schema_provenance={name: data["sha256"] for name, data in provenance().items()},
        executables=executable_facts,
        java=java,
        _error=first_error,
    )


def _observe(
    name: str, executable: str, command: str, checkpoint: Callable[[], None] | None
) -> ObservedExecutable:
    on_path = shutil.which(command)
    shadowed = on_path is not None and Path(on_path).resolve() != Path(executable).resolve()
    return ObservedExecutable(
        name, Path(executable).name, executable_digest(executable, checkpoint=checkpoint), shadowed
    )


def _java(checkpoint: Callable[[], None] | None = None) -> ToolIdentity | None:
    if checkpoint is not None:
        checkpoint()
    home = os.environ.get("JAVA_HOME")
    path = (
        str(Path(home) / "bin" / ("java.exe" if os.name == "nt" else "java"))
        if home
        else shutil.which("java")
    )
    return identify("Java", path, ("-version",), timeout=5, checkpoint=checkpoint) if path else None
