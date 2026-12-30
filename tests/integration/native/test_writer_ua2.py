# SPDX-License-Identifier: AGPL-3.0-only
"""Qualify a bounded Writer PDF/UA-2 export using the real selected validator."""

import json
import platform
from importlib.resources import files
from pathlib import Path

import pytest

from odfa11y.api import PdfTarget, Plan, Profile, SarifRequest, Tools, audit, run, verify_evidence
from tests.fixtures.pdf import declare_wtpdf_specimen, namespace_writer


def test_writer_ua2_native_claim_and_validator_agree(tmp_path: Path, external_tool) -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        pytest.skip("This export combination has been qualified on macOS.")
    tools = Tools(
        soffice=external_tool("soffice", "libreoffice"),
        verapdf=external_tool("verapdf"),
    )
    office = tools.resolve(libreoffice=True).libreoffice
    assert office is not None
    if office.identity.version != "26.8.4.1":
        pytest.skip(f"Writer version {office.identity.version} is outside this qualified pin.")
    original = files("odfa11y").joinpath("examples/first-run.fodt").read_text(encoding="utf-8")
    source = tmp_path / "source.fodt"
    source.write_text(
        original.replace("<office:meta>", "<office:meta><dc:title>Garden orientation</dc:title>"),
        encoding="utf-8",
    )
    evidence = tmp_path / "evidence"
    result = run(
        source,
        Plan.for_source(source),
        evidence,
        tools=tools,
        profile=Profile.PRODUCTION,
        pdf_target=PdfTarget.UA2,
    )
    assert result.passed, result.as_dict()
    assert verify_evidence(evidence).completeness == "passed"
    bad = audit(evidence / "remediated.pdf", tools=tools, pdf_target=PdfTarget.WTPDF_ACCESSIBILITY)
    assert bad.outcome_kind != "passed"
    assert any(
        "declaration" in item.message.lower() for row in bad.reports for item in row.findings
    )
    specimen = tmp_path / "standalone-wtpdf-specimen.pdf"
    declare_wtpdf_specimen(evidence / "remediated.pdf", specimen)
    for target in (PdfTarget.WTPDF_ACCESSIBILITY, PdfTarget.WTPDF_REUSE):
        assert audit(specimen, tools=tools, pdf_target=target).outcome_kind == "passed"


@pytest.mark.usefixtures("required_verapdf")
@pytest.mark.parametrize(
    "target", [PdfTarget.UA2, PdfTarget.WTPDF_ACCESSIBILITY, PdfTarget.WTPDF_REUSE]
)
def test_noncompliance_sarif_uses_a_profile_neutral_rule(
    tmp_path: Path,
    external_tool,
    target: PdfTarget,
) -> None:
    base = tmp_path / "unmapped-role.pdf"
    namespace_writer(resolves=False).write(base)
    if target is PdfTarget.UA2:
        specimen = base
    else:
        specimen = tmp_path / "wtpdf-unmapped-role.pdf"
        declare_wtpdf_specimen(base, specimen)
    options = SarifRequest(tmp_path)
    result = audit(
        specimen, pdf_target=target, tools=Tools(verapdf=external_tool("verapdf")), sarif=options
    )
    assert result.outcome_kind == "errors"
    assert result.failures == ()
    assert result.representation is not None
    assert result.representation.payload is not None
    payload = result.representation.payload.decode("utf-8")
    assert str(tmp_path) not in payload
    (sarif_run,) = json.loads(payload)["runs"]
    (rule,) = [item for item in sarif_run["tool"]["driver"]["rules"] if item["id"] == "PDFUA001"]
    label = "veraPDF reports a failed validation rule."
    assert rule["shortDescription"]["text"] == label
    findings = [item for item in sarif_run["results"] if item["ruleId"] == "PDFUA001"]
    assert findings
    assert all(item["message"]["text"] == label for item in findings)
    assert sarif_run["artifacts"] == [{"location": {"uri": specimen.name}}]
