# SPDX-License-Identifier: AGPL-3.0-only
"""Writer retains language-tagged text and exports explicit paragraph/inline language tags."""

lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from pypdf import PdfReader

from odfa11y.api import FileTarget, plan, publish_remediation
from odfa11y.application.export import export_document
from odfa11y.application.tools import Tools
from odfa11y.audit import audit_odf
from odfa11y.families.text.language.audit import LanguageMeasurements, MeasuredLanguages
from odfa11y.odf import OdfDocument, validate
from odfa11y.rules import registry as rules
from odfa11y.targets import require_target
from tests.fixtures.measurements import measured, measurement
from tests.fixtures.paths import TESTS
from tests.fixtures.plans import plan_header


@pytest.mark.parametrize("case", ["positive", "negative"])
def test_writer_language_source_decision_and_pdf_tags(
    case: str, tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    source = TESTS / "corpus/structure" / f"language-{case}.odt"
    report = audit_odf(source)
    assert (rules.LANG001.id in {finding.rule_id for finding in report.findings}) is (
        case == "negative"
    )
    if case == "negative":
        question = next(q for q in plan(source).report.decisions if q.kind.id == "language.target")
        assert question.target is not None
        answers = tmp_path / "language.toml"
        answers.write_text(
            plan_header(source)
            + f'\n[decisions."language.target"."{question.target.path}"]\n'
            + f'fingerprint = "{require_target(question.target).fingerprint}"\nwestern = "fr-FR"\n'
        )
        edited = tmp_path / "reviewed.odt"
        result = publish_remediation(source, answers, output=FileTarget(edited))
        assert result.published, result.as_dict()
        assert validate(OdfDocument.open(edited)).count == validate(OdfDocument.open(source)).count
        source = edited
        report = audit_odf(source)
    rows = measured(measurement(report, LanguageMeasurements).effective_languages)
    assert any(isinstance(row, MeasuredLanguages) and row.western == "fr-FR" for row in rows)
    output = tmp_path / "language.pdf"
    export_document(source, output, Tools(soffice=external_tool("soffice", "libreoffice")))
    reader = PdfReader(output)
    assert "Bonjour." in "\n".join(page.extract_text() for page in reader.pages)
    pending = [reader.root_object["/StructTreeRoot"]]
    languages = []
    while pending:
        node = pending.pop().get_object()
        if not isinstance(node, dict):
            continue
        if value := node.get("/Lang"):
            languages.append(str(value))
        kids = node.get("/K", [])
        pending.extend(kids if isinstance(kids, list) else [kids])
    assert "fr-FR" in languages
