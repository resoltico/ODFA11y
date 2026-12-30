# SPDX-License-Identifier: AGPL-3.0-only
"""The explicit native operations selected by an application use case."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Protocol

from odfa11y.audit.export import Exporter
from odfa11y.native.libreoffice import export_pdfua, find_soffice, identify_soffice
from odfa11y.native.process import Checkpoint
from odfa11y.native.process import identify as identify_tool
from odfa11y.native.verapdf import Validator, find_verapdf, run_verapdf
from odfa11y.pdf.fidelity.compare import Rasterizer, render_pages
from odfa11y.tool_identity import ToolIdentity
from odfa11y.tool_timeout import Timeout


class ValidatorIdentity(Protocol):
    """Identify a selected veraPDF executable."""

    def __call__(
        self,
        name: str,
        executable: str,
        arguments: tuple[str, ...],
        /,
        *,
        timeout: float = Timeout.DEFAULT,
        env: Mapping[str, str] | None = None,
    ) -> ToolIdentity:
        """Return the identity measured from the executable."""
        ...


class OfficeIdentity(Protocol):
    """Identify the selected LibreOffice within the requested native-call duration."""

    def __call__(
        self,
        executable: str,
        /,
        *,
        timeout: float = Timeout.DEFAULT,
        env: Mapping[str, str] | None = None,
    ) -> ToolIdentity:
        """Return the executable's reported identity."""
        ...


type Locator = Callable[[str | Path | None], str]


@dataclass(frozen=True, slots=True)
class NativeTools:
    """Inject native behavior without replacing module attributes."""

    export: Exporter = export_pdfua
    validate: Validator = run_verapdf
    identify: OfficeIdentity = identify_soffice
    render: Rasterizer = render_pages
    locate: Locator = find_soffice
    validator: Locator = find_verapdf
    identify_validator: ValidatorIdentity = identify_tool

    def bind(self, checkpoint: Checkpoint | None) -> NativeTools:
        """Associate native operations with one invocation's cooperative checkpoint."""
        if checkpoint is None:
            return self
        return NativeTools(
            export=_bind(self.export, export_pdfua, checkpoint),
            validate=_bind(self.validate, run_verapdf, checkpoint),
            identify=_bind(self.identify, identify_soffice, checkpoint),
            render=_bind(self.render, render_pages, checkpoint),
            locate=_bind(self.locate, find_soffice, checkpoint),
            validator=_bind(self.validator, find_verapdf, checkpoint),
            identify_validator=_bind(self.identify_validator, identify_tool, checkpoint),
        )


def _bind[**P, R](
    operation: Callable[P, R], built_in: Callable[..., R], checkpoint: Checkpoint
) -> Callable[P, R]:
    if operation is built_in:
        return partial(built_in, checkpoint=checkpoint)

    def checked(*args: P.args, **kwargs: P.kwargs) -> R:
        checkpoint()
        result = operation(*args, **kwargs)
        checkpoint()
        return result

    return checked
