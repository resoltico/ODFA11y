# SPDX-License-Identifier: AGPL-3.0-only
"""Spreadsheets authored by LibreOffice itself: audited, edited, reloaded, exported and compared."""

import json
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from pypdf import PdfReader

from odfa11y.application.tools import Tools
from odfa11y.audit import audit_odf
from odfa11y.audit.package import PackageMeasurements
from odfa11y.families.spreadsheet.audit import SpreadsheetMeasurements
from odfa11y.native.libreoffice import export_pdfua
from odfa11y.native.process import run_bounded
from odfa11y.odf import OdfDocument, Part
from odfa11y.pdf.fidelity import compare_pdfs
from odfa11y.plans.fidelity import Pagination
from odfa11y.rules import registry as rules
from odfa11y.status import Profile, WarningPolicy
from odfa11y.targets import require_target
from tests.fixtures.answers import (
    graphic_answer,
    graphic_inputs,
    metadata_input,
)
from tests.fixtures.measurements import measured, measurement
from tests.fixtures.native import export_settings, validate_pdfua
from tests.fixtures.operations import apply_answers, assert_refused
from tests.fixtures.plans import reviewed_plan
from tests.fixtures.runs import STAGE_NAMES, RunSettings, execute
from tests.fixtures.spreadsheets import (
    HIDDEN_SHEET_STYLE,
    data_sheet,
    make_spreadsheet,
    picture,
    reviewed_sheet_names,
    row,
    sheet,
    text_cell,
)
lazy from odfa11y.run.record import RunRecord

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQ"
    "GAhKmMIQAAAABJRU5ErkJggg=="
)
ALT = "<svg:title>Sample</svg:title><svg:desc>A one pixel sample picture</svg:desc>"
LINK = (
    '<text:a xlink:href="https://example.org/a" xlink:type="simple">https://example.org/a</text:a>'
)
REFERENCE = 'table:formula="of:=[$Data.A1]"'


def author(directory: Path, soffice: str, *sheets: str, styles: str = "") -> Path:
    """Have LibreOffice itself write a package from a flat description.

    Returns
    -------
    Path
        An ``.ods`` that LibreOffice saved, not one this repository assembled.

    """
    flat = make_spreadsheet(directory, "flat", *sheets, automatic_styles=styles)
    out = directory / "authored"
    command = [
        soffice,
        f"-env:UserInstallation={(directory / 'profile').as_uri()}",
        "--headless",
        "--nologo",
        "--nodefault",
        "--nolockcheck",
        "--nofirststartwizard",
        "--convert-to",
        "ods",
        "--outdir",
        str(out),
        str(flat),
    ]
    result = run_bounded(command, timeout=120)
    output = out / f"{flat.stem}.ods"
    assert result.returncode == 0, result
    assert output.is_file(), result
    return output


def problem_sheets() -> tuple[str, ...]:
    merged = row(
        text_cell("Total", 'table:number-columns-spanned="2"'), "<table:covered-table-cell/>"
    )
    hidden = row(text_cell("Pears"), text_cell("4"), attributes='table:visibility="collapse"')
    return (
        sheet(
            "Sheet1",
            row(text_cell("Item"), text_cell("Amount")),
            row(text_cell("Apples"), text_cell("3")),
            hidden,
            merged,
            row(text_cell("x", REFERENCE), text_cell(LINK)),
            row(picture("Logo", data=PNG), text_cell("after")),
        ),
        sheet("Data", row(text_cell("x")), style="taHidden"),
        sheet("Blank", row("<table:table-cell/>")),
    )


def clean_sheets() -> tuple[str, ...]:
    return (
        sheet(
            "Fruit",
            row(text_cell("Item"), text_cell("Amount")),
            row(text_cell("Apples"), text_cell("3")),
            row(picture("Logo", alt=ALT, data=PNG), text_cell("Pears")),
            header_rows=1,
        ),
    )


def pdf_text(path: Path) -> str:
    return " ".join(page.extract_text() for page in PdfReader(path).pages)


def stages(record: RunRecord) -> dict[str, str]:
    return {stage.name: stage.outcome.status for stage in record.stages}


def test_libreoffice_authored_packages_are_recognised_and_audited(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    source = author(
        tmp_path,
        external_tool("soffice", "libreoffice"),
        *problem_sheets(),
        styles=HIDDEN_SHEET_STYLE,
    )
    document = OdfDocument.open(source)
    assert document.layout == "package"
    assert document.kind is not None
    assert document.kind.family.value == "spreadsheet"
    report = audit_odf(source, schema=True)
    spreadsheet_rules = {f.rule_id for f in report.findings if f.rule_id.startswith("SHEET")}
    assert spreadsheet_rules == {rules.SHEET002.id, rules.SHEET003.id}
    assert {
        rules.TABLE004.id,
        rules.TABLE005.id,
        rules.GRAPHIC001.id,
        rules.LINK002.id,
        rules.ORDER003.id,
    } <= {finding.rule_id for finding in report.findings}
    hidden = next(f for f in report.findings if f.rule_id == rules.ORDER003.id)
    assert hidden.details == {"sheets": ["Data"], "rows": 1, "columns": 0}
    assert measured(measurement(report, PackageMeasurements).family) == "spreadsheet"
    assert measured(measurement(report, SpreadsheetMeasurements).count) == 3


def test_a_plan_on_a_libreoffice_authored_package_reloads_and_prints_the_new_name(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    source = author(tmp_path, soffice, *problem_sheets(), styles=HIDDEN_SHEET_STYLE)
    fingerprint = next(
        str(require_target(d.target).fingerprint)
        for d in audit_odf(source).decisions
        if d.kind.id == "graphic.alternative"
    )
    plan = [
        reviewed_sheet_names(source, {"Sheet1": "Fruit prices", "Blank": "Spare"}),
        graphic_inputs({"Logo": graphic_answer("Logo", "A sample picture", fingerprint)}),
    ]
    output = tmp_path / "remediated.ods"
    result = apply_answers(source, output, plan)
    assert result.changed
    assert OdfDocument.open(output).tree(Part.SETTINGS).xpath(
        "//config:config-item-map-named[@config:name='ScriptConfiguration']/config:config-item-map-entry/@config:name",
        namespaces={"config": "urn:oasis:names:tc:opendocument:xmlns:config:1.0"},
    ) == ["Fruit prices", "Data", "Spare"]
    after = {f.rule_id for f in audit_odf(output, schema=True).findings}
    assert not {rules.SHEET002.id, rules.GRAPHIC001.id} & after
    export = export_settings("calc_pdf_Export", soffice, profile_dir=tmp_path / "profile")
    before_pdf = tmp_path / "source.pdf"
    after_pdf = tmp_path / "remediated.pdf"
    export_pdfua(source, before_pdf, export)
    export_pdfua(output, after_pdf, export)
    before_text = pdf_text(before_pdf)
    after_text = pdf_text(after_pdf)
    assert "Fruit prices" in after_text
    assert "Fruit prices" not in before_text
    assert "Apples" in after_text
    assert not apply_answers(output, tmp_path / "again.ods", plan).changed


def test_a_sheet_a_libreoffice_formula_refers_to_is_not_renamed(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    source = author(
        tmp_path,
        external_tool("soffice", "libreoffice"),
        *problem_sheets(),
        styles=HIDDEN_SHEET_STYLE,
    )
    output = tmp_path / "remediated.ods"
    assert_refused(
        apply_answers(source, output, [reviewed_sheet_names(source, {"Data": "Notes"})]),
        match="may refer to it by name",
    )
    assert not output.exists()


@pytest.mark.usefixtures("required_verapdf")
def test_the_pipeline_exports_a_calc_spreadsheet_and_audits_its_pdf(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    source = author(tmp_path, soffice, *clean_sheets())
    plan = [metadata_input(language="en-GB")]
    options = RunSettings(tools=Tools(soffice=soffice))
    record = execute(
        source, reviewed_plan(source, plan, Pagination.SAME()), tmp_path / "out", options
    )
    reached = stages(record)
    assert all(reached[name] == "passed" for name in STAGE_NAMES[:6]), record.as_dict()
    pdf_stage = next(stage for stage in record.stages if stage.name == "audit-pdf")
    assert pdf_stage.report is not None
    pdf_rules = {f.rule_id for f in pdf_stage.report.findings}
    assert pdf_rules == {rules.PDF009.id, rules.PDF016.id}, record.as_dict()
    assert validation_failures(tmp_path / "out" / "remediated.pdf", external_tool("verapdf")) == {
        ("7.2", "43")
    }
    assert reached["audit-pdf"] == reached["fidelity"] == "passed"
    run = json.loads((tmp_path / "out" / "run.json").read_text())
    assert run["document"]["kind"]["family"] == "spreadsheet"
    assert {"source.pdf", "remediated.pdf", "remediated.ods"} <= set(
        json.loads((tmp_path / "out" / "manifest.json").read_text())["files"]
    )
    assert "Apples" in pdf_text(tmp_path / "out" / "remediated.pdf")
    assert 'id="review-questions"' in (tmp_path / "out" / "REVIEW.html").read_text()


def test_renaming_a_sheet_changes_the_printed_header_and_the_fidelity_gate_says_so(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    source = author(tmp_path, soffice, *clean_sheets())
    plan = [reviewed_sheet_names(source, {"Fruit": "Fruit prices"})]
    record = execute(
        source,
        reviewed_plan(source, plan, Pagination.SAME()),
        tmp_path / "out",
        RunSettings(tools=Tools(soffice=soffice)),
    )
    assert stages(record)["remediate"] == "passed"
    report = compare_pdfs(
        tmp_path / "out" / "source.pdf", tmp_path / "out" / "remediated.pdf", Pagination.SAME()
    ).report
    assert rules.FIDELITY003.id in {f.rule_id for f in report.findings}
    assert record.failed_stage == "fidelity", record.as_dict()


@pytest.mark.usefixtures("required_verapdf")
def test_the_production_profile_rejects_known_invalid_calc_exports(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    verapdf = external_tool("verapdf")
    source = author(tmp_path, soffice, *clean_sheets())
    options = RunSettings(
        tools=Tools(soffice=soffice, verapdf=verapdf),
        profile=Profile.PRODUCTION,
        warning_policy=WarningPolicy.STRICT,
    )
    record = execute(
        source,
        reviewed_plan(source, [metadata_input(language="en-GB")], Pagination.SAME()),
        tmp_path / "out",
        options,
    )
    reached = stages(record)
    assert reached["export-source"] == reached["export-remediated"] == "passed"
    failures = validation_failures(tmp_path / "out" / "remediated.pdf", verapdf)
    pdf_stage = next(stage for stage in record.stages if stage.name == "audit-pdf")
    assert pdf_stage.report is not None
    pdf_rules = {f.rule_id for f in pdf_stage.report.findings}
    assert pdf_rules == {rules.PDF009.id, rules.PDF016.id}, record.as_dict()
    assert failures == {("7.2", "43")}
    candidate_stage = next(stage for stage in record.stages if stage.name == "audit-remediated")
    assert candidate_stage.report is not None
    assert {finding.rule_id for finding in candidate_stage.report.findings} == {rules.SCHEMA001.id}
    remediation = next(stage.remediation for stage in record.stages if stage.name == "remediate")
    assert remediation is not None
    assert remediation.schema.new_count == 0
    assert record.failed_stage == "audit-remediated", record.as_dict()
    assert reached["audit-pdf"] == "gate-failed"
    assert reached["validate-pdf"] == "gate-failed"
    assert reached["fidelity"] == "passed"


def test_data_sheets_authored_by_libreoffice_keep_their_header_rows(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    source = author(
        tmp_path, external_tool("soffice", "libreoffice"), data_sheet("Prices", header_rows=1)
    )
    assert rules.TABLE004.id not in {f.rule_id for f in audit_odf(source).findings}


def validation_failures(pdf: Path, verapdf: str) -> set[tuple[str, str]]:
    """Require independent validation to find only the known Calc exporter defects.

    Returns
    -------
    set[tuple[str, str]]
        Failed clause/test pairs, empty for an exporter that conforms.

    """
    result = validate_pdfua(pdf, executable=verapdf)
    failures = {(f.clause, f.test_number) for f in result.failures}
    assert failures == {("7.2", "43")}, result.failures
    return failures
