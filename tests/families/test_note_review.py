# SPDX-License-Identifier: AGPL-3.0-only
"""Footnotes and page annotations consistently require review under strict acceptance."""

lazy from pathlib import Path

import pytest
from lxml import etree

from odfa11y.audit import audit_odf
from odfa11y.odf import OdfDocument, Part, qn, select_elements, validate
from odfa11y.report import Report, Severity, outcome_kind
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from tests.fixtures.paths import TESTS

ROOT = TESTS


@pytest.mark.parametrize("family", ["text", "presentation", "drawing"])
def test_notes_warn_consistently_and_fail_strict_acceptance(tmp_path: Path, family: str) -> None:
    if family == "text":
        source = ROOT / "corpus/footnotes.odt"
    else:
        suffix = ".odp" if family == "presentation" else ".odg"
        document = OdfDocument.open(ROOT / "corpus/families" / (f"fruit-{family}" + suffix))
        baseline = validate(document)
        [page] = select_elements(document.tree(Part.CONTENT), "//draw:page")
        annotation = etree.SubElement(page, qn("office", "annotation"))
        etree.SubElement(annotation, qn("text", "p")).text = "Review this relationship."
        source = document.save(tmp_path / ("notes" + suffix))
        assert validate(OdfDocument.open(source)).count == baseline.count
    observed = audit_odf(source)
    notes = [finding for finding in observed.findings if finding.rule_id == rules.NOTE001.id]
    assert notes
    assert all(finding.severity == Severity.WARNING for finding in notes)
    scope = Report(kind=ReportKind.ODF, subject=source.name, findings=notes)
    assert outcome_kind([scope], strict=True) == "strict-warnings"
    assert outcome_kind([scope], strict=False) == "passed"
