# SPDX-License-Identifier: AGPL-3.0-only
"""Profile and contrast controls authored independently of the inspectors."""

import json
from pathlib import Path
from typing import cast

import pytest
from pypdf.generic import DictionaryObject, NameObject

from odfa11y.api import audit
from odfa11y.contrast import ContrastMeasurements, MeasuredContrast
from odfa11y.pdf.audit import inspect_pdf
from odfa11y.pdf.structure.checks import PdfStructureMeasurements
from odfa11y.pdf.validation import PdfTarget
from tests.fixtures.native import native_fakes
from tests.fixtures.pdf import namespace_writer, set_page_content
from tests.fixtures.schema import assert_record_schema


@pytest.mark.parametrize("resolves", [True, False])
def test_pdf2_namespace_resolves_custom_role_or_reports_the_unmapped_type(
    tmp_path: Path,
    resolves: bool,
) -> None:
    path = tmp_path / "namespace.pdf"
    writer = namespace_writer(resolves=resolves)
    tree = cast(DictionaryObject, writer.root_object["/StructTreeRoot"])
    tree[NameObject("/RoleMap")] = DictionaryObject({
        NameObject("/ReviewParagraph"): NameObject("/Span"),
    })
    writer.write(path)
    inspected = inspect_pdf(path, target=PdfTarget.UA2)
    assert ("PDF012" in {finding.rule_id for finding in inspected.report.findings}) is not resolves
    assert "PDF002" not in {finding.rule_id for finding in inspected.report.findings}
    resolved = next(
        item.resolved_roles
        for item in inspected.report.facts
        if isinstance(item, PdfStructureMeasurements) and item.resolved_roles is not None
    )
    assert resolved.get("P", 0) == int(resolves)
    result = audit(path, pdf_target=PdfTarget.UA2, native_tools=native_fakes())
    document = json.loads(json.dumps(assert_record_schema(result)))
    (result,) = document["inputs"]
    facts = {fact["producer"]: fact for report in result["reports"] for fact in report["facts"]}
    assert facts["pdf-structure"]["role_map"] == {"ReviewParagraph": "Span"}
    assert facts["pdf-namespace-roles"]["roles"] == [
        {
            "namespace": "https://example.invalid/review",
            "tag": "ReviewParagraph",
            "resolved_role": "P" if resolves else None,
        }
    ]


@pytest.mark.parametrize("tagged", [True, False])
def test_solid_page_and_text_measure_the_same_inside_marked_content(
    tmp_path: Path,
    tagged: bool,
) -> None:
    path = tmp_path / "contrast.pdf"
    writer = namespace_writer()
    paint = "q 1 1 1 rg 0 0 100 100 re f Q"
    text = "BT 0.9 0.9 0.9 rg /F1 12 Tf 24 80 Td (Text) Tj ET"
    if tagged:
        paint = f"/Artifact BMC {paint} EMC"
        text = f"/P <</MCID 0>> BDC {text} EMC"
    set_page_content(writer, writer.pages[0], f"{paint} {text}")
    writer.write(path)
    report = inspect_pdf(path, target=PdfTarget.UA2).report
    (measured,) = next(
        item.contrast for item in report.facts if isinstance(item, ContrastMeasurements)
    )
    assert isinstance(measured, MeasuredContrast)
    assert measured.ratio == pytest.approx(1.25386266)
    assert "CONTRAST001" in {finding.rule_id for finding in report.findings}
