# SPDX-License-Identifier: AGPL-3.0-only
"""Own a compiled Relax NG grammar and snapshot each check's diagnostics."""

from dataclasses import dataclass
from functools import cache
from threading import Lock
lazy from pathlib import Path

from lxml import etree

from odfa11y.errors import ToolFailure


@dataclass(frozen=True, slots=True)
class RelaxNGDiagnostic:
    message: str
    path: str | None
    code: int


class CompiledRelaxNG:
    def __init__(self, path: Path) -> None:
        self._native = etree.RelaxNG(etree.parse(str(path)))
        self._lock = Lock()

    def check(self, content: etree._Element | etree._ElementTree) -> tuple[RelaxNGDiagnostic, ...]:
        """Return this check's diagnostics. A successful check returns an empty tuple."""
        with self._lock:
            try:
                if self._native.validate(content):
                    return ()
            except etree.RelaxNGValidateError as error:
                message = "The bundled Relax NG validator could not complete its check."
                raise ToolFailure(message) from error
            diagnostics = tuple(
                RelaxNGDiagnostic(error.message, error.path, error.type)
                for error in self._native.error_log
            )
        if not diagnostics:
            message = "The bundled Relax NG validator returned a failure without diagnostics."
            raise ToolFailure(message)
        return diagnostics


@cache
def compiled_relaxng(path: Path) -> CompiledRelaxNG:
    return CompiledRelaxNG(path)
