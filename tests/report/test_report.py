# SPDX-License-Identifier: AGPL-3.0-only
"""Rules, findings, rendering and exit statuses."""

import json
import re

import pytest

from odfa11y import render_json
from odfa11y.concepts.metadata import DocumentMetadata
from odfa11y.decisions import OpenDecision
from odfa11y.pdf.fidelity.compare import FidelityMeasurements
from odfa11y.remediate.catalogue import registered_kinds
from odfa11y.report import (
    RULES,
    Location,
    Report,
    Severity,
    outcome_kind,
)
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from tests.fixtures.paths import REPOSITORY
from tests.fixtures.schema import assert_record_schema


def _report() -> Report:
    report = Report[object](
        kind=ReportKind.ODF,
        subject="sample.odt",
        facts=(
            DocumentMetadata(title="T"),
            FidelityMeasurements(raster_changed_ratios=[0.0, 1.0]),
        ),
    )
    report.raise_(
        rules.LINK001,
        "Needs review",
        location=Location("content/paragraph[2]"),
        details={"text": "Two addresses"},
        decision=OpenDecision(
            registered_kinds()["text.linkify_addresses"], None, {"enabled": False}
        ),
    )
    return report


def test_json_is_an_object_for_one_report_and_an_array_for_several() -> None:
    assert_record_schema(_report())
    single = json.loads(render_json(_report()))
    assert single["schema_version"] == 1
    assert single["kind"] == "odf"
    assert single["summary"] == {"errors": 0, "warnings": 1, "info": 0}
    finding = single["findings"][0]
    assert (finding["rule_id"], finding["severity"], finding["category"]) == (
        rules.LINK001.id,
        "warning",
        "link",
    )
    assert "remedy" not in finding
    assert single["decisions"][0]["kind_id"] == "text.linkify_addresses"
    assert finding["location"] == {"path": "content/paragraph[2]", "member": None}
    several = json.loads(render_json([_report(), _report()]))
    assert isinstance(several, list)
    assert len(several) == 2


def test_message_defaults_to_the_rule_title() -> None:
    report = Report(kind=ReportKind.ODF, subject="x")
    report.raise_(rules.META001)
    assert report.findings[0].message == rules.META001.title


@pytest.mark.parametrize(
    ("severity", "strict", "expected"),
    [
        (Severity.INFO, True, "passed"),
        (Severity.WARNING, False, "passed"),
        (Severity.WARNING, True, "strict-warnings"),
        (Severity.ERROR, False, "errors"),
        (Severity.ERROR, True, "errors"),
    ],
)
def test_exit_status_follows_highest_severity(
    severity: Severity, *, strict: bool, expected: str
) -> None:
    report = Report(kind=ReportKind.ODF, subject="x")
    rule = next(r for r in RULES.values() if r.severity is severity)
    report.raise_(rule)
    assert outcome_kind([report], strict=strict) == expected


def test_exit_status_takes_the_worst_report() -> None:
    clean, warned, failed = (Report(kind=ReportKind.ODF, subject=str(i)) for i in range(3))
    warned.raise_(rules.LINK001)
    failed.raise_(rules.META001)
    assert outcome_kind([clean, warned], strict=True) == "strict-warnings"
    assert outcome_kind([clean, warned, failed], strict=True) == "errors"
    assert outcome_kind([], strict=True) == "passed"


def test_registry_ids_severities_and_remedies_are_consistent() -> None:
    assert all(rule.id == key for key, rule in RULES.items())
    assert all(rule.title.endswith(".") for rule in RULES.values())
    assert all(re.fullmatch(r"[A-Z]+\d{3}", key) for key in RULES)


def test_rules_document_lists_exactly_the_registered_rules_with_severity_and_title() -> None:
    document = (REPOSITORY / "docs/RULES.md").read_text(encoding="utf-8")
    documented: dict[str, tuple[str, str, str]] = {}
    for line in document.splitlines():
        match = re.match(r"\| `([A-Z]+\d{3})` \| (Error|Warning|Info) \| (.+?) \| (.*?) \|", line)
        if match:
            documented[match.group(1)] = (
                match.group(2).lower(),
                match.group(3),
                match.group(4).replace("`", "").strip(),
            )
    assert documented == {
        key: (
            rule.severity.value,
            rule.title,
            ", ".join(kind.id for kind in registered_kinds().values() if rule in kind.resolves),
        )
        for key, rule in RULES.items()
    }


def test_finding_references_one_rule_without_serializing_its_implementation() -> None:
    report = Report(kind=ReportKind.ODF, subject="source.odt")
    report.raise_(rules.HEADING005, "A source-specific observation")
    [finding] = report.findings
    assert finding.rule is rules.HEADING005
    findings = report.as_dict()["findings"]
    assert isinstance(findings, list)
    [payload] = findings
    assert isinstance(payload, dict)
    assert payload["rule_id"] == rules.HEADING005.id
    assert payload["severity"] == "info"
    assert payload["category"] == "heading"
    assert payload["message"] == "A source-specific observation"
    assert "rule" not in payload


def test_questions_are_derived_from_raised_findings_and_their_actual_rules() -> None:
    report = Report(ReportKind.ODF, "sample.odt")
    kind = registered_kinds()["document.metadata"]
    question = OpenDecision(kind, None, {})
    assert report.decisions == ()
    report.raise_(rules.META001, decision=question)
    report.raise_(rules.META002, decision=question)
    assert len(report.decisions) == 1
    assert report.decisions[0].rule_ids == (rules.META001.id, rules.META002.id)
    report.findings.clear()
    assert report.decisions == ()


def test_a_finding_cannot_raise_a_question_that_does_not_address_its_rule() -> None:
    report = Report(ReportKind.ODF, "sample.odt")
    question = OpenDecision(registered_kinds()["document.metadata"], None, {})
    with pytest.raises(ValueError, match="does not address"):
        report.raise_(rules.LINK001, decision=question)
    assert report.findings == []
    assert report.decisions == ()
