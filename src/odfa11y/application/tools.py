# SPDX-License-Identifier: AGPL-3.0-only
"""One immutable selection of native executables and execution timeout."""

from dataclasses import dataclass, field
from pathlib import Path
lazy from collections.abc import Callable

from odfa11y.application.native import NativeTools
from odfa11y.budget import Budget
from odfa11y.capture import source_digest
from odfa11y.errors import PackageError, Remedy, RemedyAction, ToolUnavailable
from odfa11y.native.libreoffice import require_supported_version
from odfa11y.native.tools import LibreOffice, NativeLocale, ResolvedTools, VeraPdf
from odfa11y.tool_timeout import Timeout


@dataclass(frozen=True, slots=True)
class Tools:
    """The selected LibreOffice, veraPDF and per-native-call time limit."""

    soffice: str | Path | None = None
    verapdf: str | Path | None = None
    timeout: Timeout = field(default_factory=Timeout)
    _timeout_supplied: bool = field(default=False, init=False, repr=False, compare=False)

    def __init__(
        self,
        soffice: str | Path | None = None,
        verapdf: str | Path | None = None,
        timeout: int | float | None = None,
    ) -> None:
        """Refuse unusable durations and remember explicitly supplied timeout values."""
        object.__setattr__(self, "soffice", soffice)
        object.__setattr__(self, "verapdf", verapdf)
        object.__setattr__(self, "timeout", Timeout() if timeout is None else Timeout(timeout))
        object.__setattr__(self, "_timeout_supplied", timeout is not None)

    @property
    def timeout_supplied(self) -> bool:
        """Report whether the caller supplied a native timeout."""
        return self._timeout_supplied

    def resolve(
        self,
        *,
        libreoffice: bool = False,
        verapdf: bool = False,
        native_tools: NativeTools | None = None,
        budget: Budget | None = None,
        locale: NativeLocale | None = None,
    ) -> ResolvedTools:
        """Resolve and identify only the tools required by the selected operation."""
        active_budget = budget or Budget()
        active_budget.check_time()
        operations = (native_tools or NativeTools()).bind(active_budget.checkpoint)
        locale = locale or NativeLocale.capture()
        office = None
        validator = None
        if libreoffice:
            executable = operations.locate(self.soffice)
            identity = operations.identify(
                executable,
                timeout=active_budget.call_timeout(self.timeout),
                env=locale.child_environment(),
            )
            active_budget.check_time()
            require_supported_version(identity)
            office = LibreOffice(executable, identity, locale)
        if verapdf:
            executable = operations.validator(self.verapdf)
            identity = operations.identify_validator(
                "veraPDF",
                executable,
                ("--version",),
                timeout=active_budget.call_timeout(self.timeout),
                env=locale.child_environment(),
            )
            active_budget.check_time()
            if not identity.version or identity.version == "unknown":
                message = "The selected veraPDF executable could not be identified."
                raise ToolUnavailable(message, remedy=Remedy(RemedyAction.INSTALL_TOOL, "veraPDF"))
            validator = VeraPdf(executable, identity, locale)
        return ResolvedTools(Timeout(self.timeout), office, validator)


def executable_digest(
    executable: str, *, checkpoint: Callable[[], None] | None = None
) -> str | None:
    """Identify observable launcher bytes, independently from its reported version."""
    if checkpoint is not None:
        checkpoint()
    try:
        path = Path(executable).resolve(strict=True)
        return source_digest(path, checkpoint=checkpoint) if path.is_file() else None
    except OSError, PackageError:
        return None
