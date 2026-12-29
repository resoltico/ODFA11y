# SPDX-License-Identifier: AGPL-3.0-only
"""Real veraPDF independently rejects controlled damage to a compliant Writer export."""

import re
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DecodedStreamObject

from odfa11y.native.libreoffice import export_pdfua
from odfa11y.pdf import audit_pdfua
from odfa11y.rules import registry as rules
from tests.fixtures.native import export_settings, validate_pdfua
from tests.fixtures.writer import make_minimal_odt

SEQUENCE = re.compile(rb"/[A-Za-z0-9]+\s*<<\s*/MCID\s+(\d+)\s*>>\s*BDC")


@pytest.mark.parametrize("defect", ["unreferenced", "untagged"])
@pytest.mark.usefixtures("required_verapdf")
def test_content_errors_agree_with_verapdf_on_a_damaged_real_export(
    tmp_path: Path, external_tool: Callable[..., str], defect: str
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    verapdf = external_tool("verapdf")
    baseline = tmp_path / "baseline.pdf"
    export_pdfua(
        make_minimal_odt(tmp_path / "source.odt"),
        baseline,
        export_settings("writer_pdf_Export", soffice=soffice),
    )
    assert audit_pdfua(baseline).error_count == 0
    assert validate_pdfua(baseline, executable=verapdf).compliant
    writer = PdfWriter(clone_from=baseline)
    content = writer.pages[0].get_contents()
    assert content is not None
    data = content.get_data()
    match = SEQUENCE.search(data)
    assert match is not None, data
    replacement = (
        match[0].replace(match[1], b"100000") if defect == "unreferenced" else b"/Span BMC"
    )
    damaged = data[: match.start()] + replacement + data[match.end() :]
    stream = DecodedStreamObject()
    stream.set_data(damaged)
    writer.pages[0].replace_contents(ContentStream(stream, writer))
    path = tmp_path / "damaged.pdf"
    writer.write(path)
    report = audit_pdfua(path)
    content_rules = {f.rule_id for f in report.findings if f.rule_id.startswith("PDF02")}
    expected = (
        {rules.PDF021.id, rules.PDF022.id}
        if defect == "unreferenced"
        else {rules.PDF022.id, rules.PDF024.id}
    )
    assert content_rules == expected
    assert report.error_count != 0
    result = validate_pdfua(path, executable=verapdf)
    assert not result.compliant
    assert {(f.clause, f.test_number) for f in result.failures} == {("7.1", "3")}
