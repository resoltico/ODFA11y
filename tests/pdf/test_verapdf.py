# SPDX-License-Identifier: AGPL-3.0-only
"""Validator process and report handling with stub executables (no real veraPDF needed)."""

import os
import shlex
from pathlib import Path

import pytest
from lxml import etree

from odfa11y.errors import ToolFailure, ToolUnavailable
from odfa11y.native.verapdf import find_verapdf
from odfa11y.pdf import add_verapdf_findings
from odfa11y.pdf.validation import (
    PdfTarget,
    ValidationJob,
    ValidationMeasurements,
    parse_validation,
)
from odfa11y.report import Report
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rule_catalogue
from odfa11y.tool_identity import ToolIdentity
from tests.fixtures.measurements import measured, measurement
from tests.fixtures.native import validate_pdfua
from tests.fixtures.verapdf import FAILED_RULE, report_for, report_xml


def stub(directory: Path, output: str, *, status: int = 0) -> Path:
    """Create an executable that prints fixed output and exits with a status.

    Returns
    -------
    Path
        The executable.

    """
    if os.name == "nt":
        body = directory / "body.xml"
        body.write_text(output, encoding="utf-8")
        executable = directory / "validator-stub.cmd"
        executable.write_text(
            '@echo off\nif "%~1"=="--version" (echo veraPDF 9.9.9 & exit /b 0)\n'
            f'type "{body}"\nexit /b {status}\n',
            encoding="utf-8",
        )
    else:
        executable = directory / "validator-stub"
        executable.write_text(
            '#!/bin/sh\nif [ "$1" = --version ]; then echo veraPDF 9.9.9; exit 0; fi\n'
            f"printf '%s\\n' {shlex.quote(output)}\nexit {status}\n",
            encoding="utf-8",
        )
        executable.chmod(0o700)
    return executable


def parse(xml: bytes, *, compliant: bool = False, target: PdfTarget = PdfTarget.UA1):
    return parse_validation(
        xml,
        job=ValidationJob(Path("fixture.pdf"), 0),
        target=target,
        identity=ToolIdentity("veraPDF", "9.9.9"),
        returncode=int(not compliant),
    )


def pdf_subject(directory: Path, name: str = "in.pdf") -> Path:
    pdf = directory / name
    pdf.touch()
    return pdf


def test_compliant_report_is_parsed_with_identity(tmp_path: Path) -> None:
    pdf = pdf_subject(tmp_path)
    executable = stub(tmp_path, report_for(report_xml(compliant=True), pdf))
    result = validate_pdfua(pdf, executable=executable)
    assert result.compliant
    assert result.failures == ()
    assert (result.identity.name, result.identity.version) == ("veraPDF", "9.9.9")
    assert result.profile == "PDF/UA-1 validation profile"


def test_failed_rules_keep_their_standard_identity_and_sample_contexts(tmp_path: Path) -> None:
    pdf = pdf_subject(tmp_path)
    executable = stub(tmp_path, report_for(report_xml(compliant=False), pdf), status=1)
    result = validate_pdfua(pdf, executable=executable)
    assert not result.compliant
    (failure,) = result.failures
    assert (failure.specification, failure.clause, failure.test_number) == (
        "ISO 14289-1:2014",
        "7.1",
        "10",
    )
    assert failure.failed_checks == 4
    assert failure.contexts == ("root/a", "root/b", "root/c", "root/d")
    assert failure.messages == ("one", "two", "three", "four")
    report = Report(kind=ReportKind.PDF_VALIDATION, subject="in.pdf")
    add_verapdf_findings(report, result)
    finding = report.findings[0]
    assert finding.rule_id == rule_catalogue.PDFUA001.id
    assert "clause 7.1 test 10" in finding.message
    assert finding.details["failed_checks"] == 4
    assert measured(measurement(report, ValidationMeasurements).identity).compliant is False


@pytest.mark.parametrize("status", [1, 7])
def test_compliant_report_cannot_override_failed_exit_status(tmp_path: Path, status: int) -> None:
    pdf = pdf_subject(tmp_path)
    executable = stub(tmp_path, report_for(report_xml(compliant=True), pdf), status=status)
    with pytest.raises(ToolFailure, match="exit status"):
        validate_pdfua(pdf, executable=executable)


@pytest.mark.parametrize(
    ("output", "status", "message"),
    [
        ("not XML", 0, "parse"),
        ("<report/>", 0, "exactly one validationReport"),
        (report_xml(compliant=True, status="failed to parse"), 0, "could not process"),
        ("", 1, "veraPDF failed"),
    ],
)
def test_execution_and_report_failures_are_distinct_from_non_compliance(
    tmp_path: Path, output: str, status: int, message: str
) -> None:
    pdf = pdf_subject(tmp_path)
    with pytest.raises(ToolFailure, match=message):
        validate_pdfua(pdf, executable=stub(tmp_path, report_for(output, pdf), status=status))


def test_missing_validator_is_a_not_found_error(tmp_path: Path) -> None:
    with pytest.raises(ToolUnavailable):
        find_verapdf(tmp_path / "absent")


@pytest.mark.parametrize("namespace", ["default", "prefixed"])
def test_namespaced_report_elements_keep_failure_details(namespace: str) -> None:
    source = report_xml(compliant=False)
    uri = "urn:verapdf:report"
    if namespace == "default":
        xml = source.replace("<report>", f'<report xmlns="{uri}">').encode()
    else:
        root = etree.fromstring(source.encode())
        for node in root.iter():
            node.tag = f"{{{uri}}}{node.tag}"
        xml = etree.tostring(root)
        assert b"<ns0:" in xml
    result = parse(xml)
    assert not result.compliant
    assert result.identity.version == "9.9.9"
    assert result.failures[0].description == "The catalog shall include DisplayDocTitle."
    assert result.failures[0].contexts[0] == "root/a"
    assert result.failures[0].messages[0] == "one"


@pytest.mark.parametrize("value", ["no", "", "-1", "1.5", "\u0661"])
def test_malformed_failed_check_count_is_a_tool_failure(value: str) -> None:
    xml = report_xml(compliant=False).replace('failedChecks="4"', f'failedChecks="{value}"')
    with pytest.raises(ToolFailure, match="malformed failedChecks"):
        parse(xml.encode())


@pytest.mark.parametrize(
    ("total", "emitted", "error"),
    [
        (None, 1, "missing failedChecks"),
        (0, 0, "inconsistent failedChecks"),
        (0, 1, "inconsistent failedChecks"),
        (3, 4, "inconsistent failedChecks"),
        (8, 9, "inconsistent failedChecks"),
        (4, 0, None),
        (4, 1, None),
        (4, 4, None),
        (12, 10, None),
    ],
)
def test_failed_rule_total_accounts_for_all_emitted_samples(
    total: int | None,
    emitted: int,
    error: str | None,
) -> None:
    root = etree.fromstring(report_xml(compliant=False).encode())
    (failed,) = root.xpath(".//rule[@status='failed']")
    for existing in failed.findall("./check"):
        failed.remove(existing)
    if total is None:
        del failed.attrib["failedChecks"]
    else:
        failed.set("failedChecks", str(total))
    for index in range(emitted):
        check = etree.SubElement(failed, "check", status="failed")
        etree.SubElement(check, "context").text = f"object {index + 1}"
        etree.SubElement(check, "errorMessage").text = "Invented failed check."
    # A verbose report may also include passed checks.
    etree.SubElement(failed, "check", status="passed")
    xml = etree.tostring(root)
    if error is not None:
        with pytest.raises(ToolFailure, match=error):
            parse(xml)
    else:
        (failure,) = parse(xml).failures
        assert failure.failed_checks == total
        assert len(failure.contexts) == len(failure.messages) == min(emitted, 8)


@pytest.mark.parametrize(
    ("attribute", "value", "error"),
    [
        ("specification", None, "missing specification"),
        ("clause", " ", "missing clause"),
        ("testNumber", None, "missing testNumber"),
        ("testNumber", "one", "malformed testNumber"),
        ("testNumber", "0", "invalid testNumber"),
    ],
)
def test_failed_rule_requires_an_authoritative_identifier(
    attribute: str,
    value: str | None,
    error: str,
) -> None:
    root = etree.fromstring(report_xml(compliant=False).encode())
    (failed,) = root.xpath(".//rule[@status='failed']")
    if value is None:
        del failed.attrib[attribute]
    else:
        failed.set(attribute, value)
    with pytest.raises(ToolFailure, match=error):
        parse(etree.tostring(root))


def test_malformed_compliance_boolean_is_a_tool_failure() -> None:
    xml = report_xml(compliant=True).replace('isCompliant="true"', 'isCompliant="perhaps"')
    with pytest.raises(ToolFailure, match="malformed isCompliant"):
        parse(xml.encode())


def test_native_report_bytes_are_not_repaired_before_xml_validation(tmp_path: Path) -> None:
    body = report_xml(compliant=True).encode()
    body = body.replace(b"</report>", b"<unused>\xff</unused></report>")
    payload = tmp_path / "raw-report.xml"
    payload.write_bytes(body)
    executable = stub(tmp_path, "placeholder")
    executable.write_text(
        f'@echo off\r\ntype "{payload}"\r\n'
        if os.name == "nt"
        else "#!/bin/sh\ncat " + shlex.quote(str(payload)) + "\n"
    )
    with pytest.raises(ToolFailure, match="parse the veraPDF report as XML"):
        validate_pdfua(pdf_subject(tmp_path, "input.pdf"), executable=executable)


@pytest.mark.parametrize(
    ("compliant", "failed", "rules"),
    [("false", 1, ""), ("false", 0, ""), ("true", 1, FAILED_RULE), ("false", 2, FAILED_RULE)],
)
def test_verdict_counts_and_failed_rule_details_must_agree(compliant, failed, rules) -> None:
    xml = report_xml(compliant=compliant == "true", failed=failed, rules=rules)
    with pytest.raises(ToolFailure, match="inconsistent"):
        parse(xml.encode())


@pytest.mark.parametrize("value", ["no", "", "-1", "1.5", "\u0661"])
def test_failed_rule_count_is_validated(value: str) -> None:
    xml = report_xml(compliant=False).replace('failedRules="1"', f'failedRules="{value}"')
    with pytest.raises(ToolFailure, match="malformed failedRules"):
        parse(xml.encode())


@pytest.mark.parametrize(
    ("original", "replacement", "message"),
    [
        ("PDF/UA-1 validation profile", "PDF/UA-2 + Tagged PDF validation profile", "profile"),
        (' profileName="PDF/UA-1 validation profile"', "", "profile"),
        ("<name>fixture.pdf</name>", "<name>other.pdf</name>", "requested PDF job"),
        ('item size="0"', 'item size="1"', "requested PDF job"),
        ("</job>", "</job><job/>", "exactly one job"),
        ("</validationReport>", "</validationReport><validationReport/>", "one validationReport"),
        ('validation-model" version="9.9.9"', 'validation-model" version="9.9.8"', "model"),
        ('totalJobs="1"', 'totalJobs="2"', "summary"),
    ],
)
def test_compliant_verdict_requires_exact_profile_and_job(
    original: str, replacement: str, message: str
) -> None:
    source = report_xml(compliant=True)
    assert parse(source.encode(), compliant=True).compliant
    assert original in source
    with pytest.raises(ToolFailure, match=message):
        parse(source.replace(original, replacement).encode(), compliant=True)


@pytest.mark.parametrize(
    ("target", "report_label"),
    [
        (PdfTarget.UA2, "PDF/UA-2 + Tagged PDF validation profile"),
        (PdfTarget.WTPDF_ACCESSIBILITY, "WTPDF 1.0 Accessibility validation profile"),
        (PdfTarget.WTPDF_REUSE, "WTPDF 1.0 Reuse validation profile"),
    ],
)
def test_selected_target_uses_only_its_observed_validator_profile(
    target: PdfTarget, report_label: str
) -> None:
    xml = report_xml(compliant=True).replace("PDF/UA-1 validation profile", report_label)
    assert parse(xml.encode(), compliant=True, target=target).profile == report_label
    with pytest.raises(ToolFailure, match="requested ua1 profile"):
        parse(xml.encode(), compliant=True)
