# SPDX-License-Identifier: AGPL-3.0-only
"""Native compound documents retain reviewed semantics and exporter failure controls."""

from zipfile import ZipFile
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from lxml import etree

from odfa11y.audit import audit_odf
from odfa11y.concepts import table_fingerprint
from odfa11y.errors import PlanError
from odfa11y.native.libreoffice import export_pdfua
from odfa11y.native.process import run_bounded
from odfa11y.odf import NS, OdfDocument, Part, qn, select_elements, validate
from odfa11y.pdf import audit_pdfua
from odfa11y.pdf.fidelity import compare_pdfs
from odfa11y.pdf.fidelity.snapshot import read_snapshot
from odfa11y.pdf.structure.checks import PdfStructureMeasurements
from odfa11y.plans.fidelity import Pagination
from odfa11y.rules import registry as rules
from tests.fixtures.answers import (
    apply_in_memory,
    header_answer,
    header_inputs,
    metadata_input,
)
from tests.fixtures.documents import Variant, make_flat
from tests.fixtures.measurements import measured, measurement
from tests.fixtures.native import export_settings, validate_pdfua
from tests.fixtures.operations import apply_answers, assert_refused
from tests.fixtures.spreadsheets import picture, reviewed_sheet_names, row, sheet, text_cell
from tests.fixtures.table_formats import NUMERIC_STYLES
from tests.integration.native.test_spreadsheet_integration import (
    ALT,
    PNG,
    REFERENCE,
    author,
    validation_failures,
)

CELL = '<table:table-cell office:value-type="string"><text:p>Label</text:p>{}</table:table-cell>'
TABLE = (
    '<table:table table:name="{}"><table:table-column/>'
    "<table:table-row>{}</table:table-row><table:table-row>"
    '<table:table-cell table:style-name="Numeric" '
    'office:value-type="float" office:value="3"><text:p>3</text:p>'
    "</table:table-cell></table:table-row></table:table>"
)
GRAPHIC = (
    '<text:p><draw:frame draw:name="Logo" text:anchor-type="paragraph" '
    'svg:width="1cm" svg:height="1cm">'
    "<draw:image><office:binary-data>"
    + PNG
    + "</office:binary-data></draw:image>"
    + ALT
    + "</draw:frame></text:p>"
)
LINK = (
    '<text:p><text:a xlink:href="https://example.test/compound" xlink:type="simple" '
    'office:name="Compound reference">Compound reference</text:a></text:p>'
)


@pytest.mark.usefixtures("required_verapdf")
def test_writer_nested_headers_graphic_and_named_link(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    flat = make_flat(
        tmp_path,
        "text",
        Variant(
            body='<office:text><text:h text:outline-level="1">Compound</text:h>'
            + TABLE.format("Outer", CELL.format(TABLE.format("Inner", CELL.format(""))))
            + GRAPHIC
            + LINK
            + "</office:text>",
            automatic_styles=NUMERIC_STYLES,
        ),
    )
    native = tmp_path / "native"
    result = run_bounded(
        [
            soffice,
            f"-env:UserInstallation={(tmp_path / 'profile').as_uri()}",
            "--headless",
            "--convert-to",
            "odt",
            "--outdir",
            str(native),
            str(flat),
        ],
        timeout=120,
    )
    source = native / f"{flat.stem}.odt"
    assert result.returncode == 0, result
    assert source.is_file(), result
    before = OdfDocument.open(source)
    tables = select_elements(before.tree(Part.CONTENT), "//table:table")
    assert len(tables) == 2
    decisions = {
        str(table.get(qn("table", "name"))): header_answer(
            columns=1, fingerprint=table_fingerprint(table, before)
        )
        for table in tables
    }
    plan = [header_inputs(decisions), metadata_input(title="Compound Writer", language="en-GB")]
    output = tmp_path / "edited.odt"
    apply_answers(source, output, plan)
    assert validate(OdfDocument.open(output)).count == validate(before).count
    assert not apply_answers(output, tmp_path / "again.odt", plan).changed
    assert not {rules.TABLE003.id, rules.TABLE002.id} & {
        f.rule_id for f in audit_odf(output).findings
    }
    pdf = tmp_path / "writer.pdf"
    export_pdfua(output, pdf, export_settings("writer_pdf_Export", soffice))
    report = audit_pdfua(pdf)
    assert measured(measurement(report, PdfStructureMeasurements).structure_tags).get("TH", 0) == 0
    assert rules.PDF016.id in {f.rule_id for f in report.findings}
    assert not {
        rules.PDF001.id,
        rules.PDF008.id,
        rules.PDF011.id,
        rules.PDF020.id,
        rules.PDF024.id,
    } & {f.rule_id for f in report.findings}
    assert validate_pdfua(pdf, executable=external_tool("verapdf")).compliant
    _assert_fidelity(source, pdf, "writer_pdf_Export", soffice)
    _resources_preserved(source, output)
    # Independently alter protected table wording after review; the stale decision rejects it.
    table = select_elements(before.tree(Part.CONTENT), "//table:table")[0]
    paragraph = select_elements(table, ".//text:p")[0]
    paragraph.text = "Changed protected label"
    snapshot = etree.tostring(before.tree(Part.CONTENT))
    with pytest.raises(PlanError, match="fingerprint mismatch"):
        apply_in_memory(before, header_inputs(decisions))
    assert etree.tostring(before.tree(Part.CONTENT)) == snapshot


@pytest.mark.usefixtures("required_verapdf")
def test_calc_formula_graphic_and_printed_header(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    source = author(
        tmp_path,
        soffice,
        sheet(
            "Fruit",
            row(text_cell("Item"), text_cell("Amount")),
            row(text_cell("x", REFERENCE), text_cell("3")),
            row(picture("Logo", alt=ALT, data=PNG), text_cell("Pears")),
            header_rows=1,
        ),
        sheet(
            "Data",
            row(text_cell("Apples"), text_cell("4")),
            row(text_cell("Pears"), text_cell("5")),
            header_rows=1,
        ),
    )
    before = OdfDocument.open(source)
    formulas = [
        cell.get(qn("table", "formula"))
        for cell in select_elements(before.tree(Part.CONTENT), "//table:table-cell[@table:formula]")
    ]
    assert formulas
    output = tmp_path / "edited.ods"
    plan = [metadata_input(title="Compound Calc", language="en-GB")]
    apply_answers(source, output, plan)
    after = OdfDocument.open(output)
    assert validate(after).count == validate(before).count
    _resources_preserved(source, output)
    assert [
        cell.get(qn("table", "formula"))
        for cell in select_elements(after.tree(Part.CONTENT), "//table:table-cell[@table:formula]")
    ] == formulas
    assert not apply_answers(output, tmp_path / "again.ods", plan).changed
    pdf = tmp_path / "calc.pdf"
    export_pdfua(output, pdf, export_settings("calc_pdf_Export", soffice))
    report = audit_pdfua(pdf)
    assert {f.rule_id for f in report.findings} == {
        rules.PDF009.id,
        rules.PDF016.id,
    }
    assert validation_failures(pdf, external_tool("verapdf")) == {("7.2", "43")}
    assert "Fruit" in read_snapshot(pdf).text
    _assert_fidelity(source, pdf, "calc_pdf_Export", soffice)
    assert_refused(
        apply_answers(
            source, tmp_path / "rejected.ods", [reviewed_sheet_names(source, {"Data": "Other"})]
        ),
        match="may refer to it by name",
    )


def _resources_preserved(source: Path, output: Path) -> None:
    with ZipFile(source) as before, ZipFile(output) as after:
        images = [name for name in before.namelist() if name.startswith("Pictures/")]
        assert images
        assert {name: before.read(name) for name in images} == {
            name: after.read(name) for name in images
        }
    for expression in ("//draw:image/@xlink:href", "//text:a/@xlink:href"):
        assert OdfDocument.open(source).tree(Part.CONTENT).xpath(
            expression, namespaces=NS
        ) == OdfDocument.open(output).tree(Part.CONTENT).xpath(expression, namespaces=NS)


def _assert_fidelity(source: Path, pdf: Path, pdf_filter: str, soffice: str) -> None:
    baseline = pdf.with_name("source-" + pdf.name)
    export_pdfua(source, baseline, export_settings(pdf_filter, soffice))
    assert compare_pdfs(baseline, pdf, Pagination.SAME()).report.error_count == 0
