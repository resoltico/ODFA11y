# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise schema projection, acceptance and evidence consistency across the run."""

import json
from importlib.resources import files
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from odfa11y import api
from odfa11y.cli import main
from odfa11y.odf import OdfDocument, PackageStorage, validate
from odfa11y.progress import Stage
from odfa11y.rules.details import DETAIL_ITEMS
from tests.evidence.test_detached_review import rewrite_manifest
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import cli_payload, read_schema
from tests.fixtures.writer import make_minimal_odt


def _plan(source: Path, answer: str = 'title = "Reviewed title"') -> Path:
    plan = source.with_suffix(".toml")
    plan.write_text(plan_header(source) + '\n[decisions."document.metadata"]\n' + answer + "\n")
    return plan


def _source_with_existing_violation(directory: Path) -> Path:
    source = make_minimal_odt(directory / "original.odt")
    package = PackageStorage(source)
    content = package.read("content.xml").replace(
        b">Body paragraph.", b' office:version="1.4">Body paragraph.'
    )
    package.write_member("content.xml", content)
    amended = directory / "existing.odt"
    package.save(amended)
    return amended


def _stage(report, name):
    return next(row["outcome"] for row in report["stages"] if row["name"] == name)


@pytest.mark.parametrize(("policy", "expected"), [("strict", 1), ("review", 0)])
def test_retained_schema_warning_follows_candidate_warning_policy(
    tmp_path: Path, capsys, policy: str, expected: int
) -> None:
    source = _source_with_existing_violation(tmp_path)
    bundle = tmp_path / "bundle"
    assert (
        main([
            "--json",
            "run",
            str(source),
            "--plan",
            str(_plan(source)),
            "--output-dir",
            str(bundle),
            "--profile",
            "source",
            "--warning-policy",
            policy,
        ])
        == expected
    )
    result = cli_payload(capsys.readouterr().out)["record"]
    assert result["failed_stage"] == ("audit-remediated" if expected else None)
    remediation = next(row["remediation"] for row in result["stages"] if row["name"] == "remediate")
    assert remediation["schema"]["new_count"] == 0
    assert remediation["schema"]["status"] == "passed"
    candidate = bundle / "remediated.odt"
    standalone_result = api.audit(candidate, schema=True, strict=True)
    assert standalone_result.outcome_kind is api.OutcomeKind.STRICT_WARNINGS
    (report,) = standalone_result.reports
    (standalone,) = [f for f in report.findings if f.rule_id == "SCHEMA001"]
    assert (
        standalone.message == "The member content.xml does not validate against the ODF 1.4 schema."
    )
    ledger = json.loads((bundle / "run.json").read_text())
    [reported] = [
        item
        for item in _stage(ledger, "audit-remediated")["report"]["findings"]
        if item["rule_id"] == "SCHEMA001"
    ]
    assert reported["details"] == standalone.details
    assert reported["message"] == standalone.message
    assert reported["details"]["count"] == validate(OdfDocument.open(candidate)).count == 1
    check = api.verify_evidence(bundle)
    assert check.completeness == "passed"
    assert check.disposition == ("blocked" if expected else "incomplete")
    assert any(
        advisory.rule == "SCHEMA001" and advisory.artifact == "candidate"
        for advisory in check.advisories
    )
    assert "SCHEMA001" in (bundle / "REVIEW.html").read_text()


@pytest.mark.parametrize("version", ["1.4", "1.2", None])
def test_clean_and_unavailable_candidate_projection_is_informational(
    tmp_path: Path, version: str | None
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", version=version or "1.4")
    if version is None:
        package = PackageStorage(source)
        package.write_member(
            "content.xml", package.read("content.xml").replace(b' office:version="1.4"', b"")
        )
        source = tmp_path / "undeclared.odt"
        package.save(source)
    bundle = tmp_path / "bundle"
    result = api.run(
        source,
        _plan(source),
        bundle,
        profile=api.Profile.SOURCE,
        warning_policy=api.WarningPolicy.REVIEW if version is None else api.WarningPolicy.STRICT,
    )
    assert result.outcome_kind is (
        api.OutcomeKind.ERRORS if version is None else api.OutcomeKind.PASSED
    )
    candidate_stage = next(item for item in result.stages if item.name is Stage.AUDIT_REMEDIATED)
    assert candidate_stage.report is not None
    retained = [
        f.as_dict() for f in candidate_stage.report.findings if f.rule_id.startswith("SCHEMA")
    ]
    (standalone,) = api.audit(bundle / "remediated.odt", schema=True).reports
    assert retained == [f.as_dict() for f in standalone.findings if f.rule_id.startswith("SCHEMA")]
    assert [finding["rule_id"] for finding in retained] == (
        [] if version == "1.4" else ["SCHEMA002"]
    )
    assert all(finding["severity"] == "info" for finding in retained)
    checked = api.verify_evidence(bundle)
    assert checked.completeness == "passed"
    assert all(not advisory.rule.startswith("SCHEMA") for advisory in checked.advisories)


def test_actual_schema_regression_refuses_the_candidate(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "original.odt")
    package = PackageStorage(source)
    page_layout = (
        '<office:automatic-styles><style:page-layout style:name="Page">'
        '<style:page-layout-properties style:margin-gutter="1cm"/>'
        "</style:page-layout></office:automatic-styles>"
    )
    package.write_member(
        "styles.xml",
        package.read("styles.xml").replace(b"<office:automatic-styles/>", page_layout.encode()),
    )
    upgraded = tmp_path / "source.odt"
    package.save(upgraded)
    assert validate(OdfDocument.open(upgraded)).count == 0
    plan = tmp_path / "version.toml"
    plan.write_text(
        plan_header(upgraded) + '\n[decisions."document.odf_version"]\nversion = "1.3"\n'
    )
    bundle = tmp_path / "bundle"
    result = api.run(upgraded, plan, bundle, profile=api.Profile.SOURCE)
    assert result.failed_stage is Stage.REMEDIATE
    remediation = next(item.remediation for item in result.stages if item.name is Stage.REMEDIATE)
    assert remediation is not None
    assert remediation.candidate is not None
    assert remediation.schema.before_count == 0
    assert remediation.schema.new_count is not None
    assert remediation.schema.new_count > 0
    assert any(item.rule_id == "SCHEMA001" for item in remediation.candidate.findings)
    assert not (bundle / "remediated.odt").exists()
    checked = api.verify_evidence(bundle)
    assert checked.completeness == "passed"
    assert checked.disposition == "blocked"


@pytest.mark.parametrize(
    "problem",
    [
        "candidate-zero",
        "source-empty",
        "candidate-empty",
        "duplicate",
        "wrong-member",
        "over-sampled",
    ],
)
def test_sealed_schema_diagnostics_require_coherent_counts_samples_and_members(
    tmp_path: Path, problem: str
) -> None:
    source = _source_with_existing_violation(tmp_path)
    bundle = tmp_path / "bundle"
    api.run(source, _plan(source), bundle, profile=api.Profile.SOURCE)
    path = bundle / "run.json"
    ledger = json.loads(path.read_text())
    source_report = _stage(ledger, "audit-source")["report"]
    candidate = _stage(ledger, "audit-remediated")["report"]
    (source_warning,) = [f for f in source_report["findings"] if f["rule_id"] == "SCHEMA001"]
    (warning,) = [f for f in candidate["findings"] if f["rule_id"] == "SCHEMA001"]
    if problem == "candidate-zero":
        _stage(ledger, "remediate")["observation"]["schema"]["candidate"].update(
            count=0, unlocated=0
        )
    elif problem == "source-empty":
        source_warning["details"]["violations"] = []
    elif problem == "candidate-empty":
        warning["details"]["violations"] = []
    elif problem == "duplicate":
        candidate["findings"].append(warning.copy())
    elif problem == "wrong-member":
        warning["location"]["member"] = "styles.xml"
    else:
        warning["details"]["violations"] *= 2
    before = (bundle / "remediated.odt").read_bytes()
    Draft202012Validator(read_schema("run")).validate(ledger)
    path.write_text(json.dumps(ledger))
    rewrite_manifest(bundle)
    verified = api.verify_evidence(bundle)
    assert verified.integrity == verified.run_format == "passed"
    assert verified.completeness == "failed"
    assert (bundle / "remediated.odt").read_bytes() == before


def test_schema_diagnostic_sample_cap_preserves_actual_total(tmp_path: Path) -> None:
    example = files("odfa11y").joinpath("examples/first-run.fodt").read_text()
    island = (
        '<math:math xmlns:math="http://www.w3.org/1998/Math/MathML">'
        "<math:mfrac><math:mi>x</math:mi></math:mfrac></math:math>"
    )
    body = "<text:p><draw:frame><draw:object>" + island + "</draw:object></draw:frame></text:p>"
    source = tmp_path / "math.fodt"
    source.write_text(example.replace("</office:text>", body * 12 + "</office:text>", 1))
    bundle = tmp_path / "bundle"
    api.run(source, _plan(source), bundle, profile=api.Profile.SOURCE)
    count = validate(OdfDocument.open(bundle / "remediated.fodt")).count
    assert count > DETAIL_ITEMS
    ledger = json.loads((bundle / "run.json").read_text())
    for stage in ("audit-source", "audit-remediated"):
        [warning] = [
            f for f in _stage(ledger, stage)["report"]["findings"] if f["rule_id"] == "SCHEMA001"
        ]
        assert warning["details"]["count"] == count
        assert len(warning["details"]["violations"]) == DETAIL_ITEMS
    assert api.verify_evidence(bundle).completeness == "passed"
