# SPDX-License-Identifier: AGPL-3.0-only
"""LibreOffice export against the built-in inspector and against real veraPDF."""

lazy from pathlib import Path

import pytest

from odfa11y.errors import OutputOccupied, ToolUnavailable
from odfa11y.native.libreoffice import export_pdfua, require_supported_version
from odfa11y.tool_identity import ToolIdentity
from tests.fixtures.native import export_settings
from tests.fixtures.writer import make_minimal_odt

WRITER = "writer_pdf_Export"
LINK_DESCRIPTION_RULES = {("7.18.1", "2"), ("7.18.5", "2")}


RICH_BODY = (
    b'<text:h text:outline-level="1" text:style-name="Heading1">Items</text:h>'
    b'<text:list><text:list-item><text:p text:style-name="Body">First</text:p></text:list-item>'
    b'<text:list-item><text:p text:style-name="Body">Second</text:p></text:list-item></text:list>'
    b'<text:p text:style-name="Body">See <text:a xlink:type="simple" '
    b'xlink:href="https://example.test/a">the site</text:a>.</text:p>'
)


def test_export_to_the_source_path_is_refused(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    with pytest.raises(OutputOccupied):
        export_pdfua(source, source, export_settings(WRITER))


def test_export_without_libreoffice_is_a_not_found_error(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "doc.odt")
    with pytest.raises(FileNotFoundError):
        export_pdfua(
            source, tmp_path / "out.pdf", export_settings(WRITER, soffice=tmp_path / "absent")
        )


@pytest.mark.parametrize(
    ("version", "diagnostic"),
    [
        ("24.2.7.2", r"install LibreOffice 26\.8 or newer"),
        ("26.7.9", r"install LibreOffice 26\.8 or newer"),
        ("unknown", "could not be established by the version probe"),
    ],
)
def test_unsupported_runtime_versions_are_refused(version: str, diagnostic: str) -> None:
    with pytest.raises(ToolUnavailable, match=diagnostic):
        require_supported_version(ToolIdentity("LibreOffice", version))


@pytest.mark.parametrize("version", ["26.8", "26.8.0.3", "27.0.0"])
def test_current_runtime_versions_are_accepted(version: str) -> None:
    require_supported_version(ToolIdentity("LibreOffice", version))
