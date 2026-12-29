# SPDX-License-Identifier: AGPL-3.0-only
"""Selected tool identities, independent of PDF interpretation and application policy."""

import os
from dataclasses import dataclass

from odfa11y.tool_identity import ToolIdentity
from odfa11y.tool_timeout import Timeout

LOCALE_VARIABLES = (
    "LANG",
    "LANGUAGE",
    "LC_ALL",
    "LC_ADDRESS",
    "LC_COLLATE",
    "LC_CTYPE",
    "LC_IDENTIFICATION",
    "LC_MEASUREMENT",
    "LC_MESSAGES",
    "LC_MONETARY",
    "LC_NAME",
    "LC_NUMERIC",
    "LC_PAPER",
    "LC_TELEPHONE",
    "LC_TIME",
)


@dataclass(frozen=True, slots=True)
class NativeLocale:
    """The locale settings selected for child processes of a single invocation."""

    variables: tuple[tuple[str, str | None], ...]

    @classmethod
    def capture(cls) -> NativeLocale:
        return cls(tuple((name, os.environ.get(name)) for name in LOCALE_VARIABLES))

    def child_environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        for name, value in self.variables:
            if value is None:
                environment.pop(name, None)
            else:
                environment[name] = value
        return environment


@dataclass(frozen=True, slots=True)
class Toolchain:
    """Native tool identities without executable paths or environment experiments."""

    libreoffice: ToolIdentity | None = None
    verapdf: ToolIdentity | None = None


@dataclass(frozen=True, slots=True)
class LibreOffice:
    executable: str
    identity: ToolIdentity
    locale: NativeLocale | None = None


@dataclass(frozen=True, slots=True)
class VeraPdf:
    executable: str
    identity: ToolIdentity
    locale: NativeLocale | None = None


@dataclass(frozen=True, slots=True)
class ResolvedTools:
    timeout: Timeout
    libreoffice: LibreOffice | None = None
    verapdf: VeraPdf | None = None
