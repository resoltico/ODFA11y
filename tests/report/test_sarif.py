# SPDX-License-Identifier: AGPL-3.0-only
"""Check SARIF schema, source identity, logical semantics and disclosure boundaries."""

import hashlib
import json
from typing import cast
lazy from pathlib import Path

import pytest
from jsonschema import Draft7Validator

from odfa11y.api import SarifRequest, audit
from odfa11y.audit import audit_odf
from odfa11y.concepts.metadata import DocumentMetadata
from odfa11y.contracts import mapping_contract
from odfa11y.errors import InvalidOption, IoFailure, PlanError
from odfa11y.progress import Step, StepState
from odfa11y.report import (
    Finding,
    Location,
    Report,
    Rule,
    Severity,
)
from odfa11y.report.model import ReportKind
from odfa11y.report.sarif import preflight_sarif, preflight_sarif_root, render_sarif
from odfa11y.rules import registry as rules
from tests.fixtures.documents import Variant, make_flat, make_package
from tests.fixtures.native import check_pdfua
from tests.fixtures.paths import TESTS
from tests.fixtures.verapdf import report_for, report_xml
from tests.pdf.test_verapdf import stub

SCHEMA = TESTS / "data/sarif/sarif-schema-2.1.0.json"


def _source(root: Path, name: str) -> Path:
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"independent artifact")
    return source


def _render(reports: list[Report], root: Path) -> dict:
    payload = json.loads(render_sarif(reports, source_root=root))
    schema = json.loads(SCHEMA.read_bytes())
    Draft7Validator.check_schema(schema)
    Draft7Validator(schema, format_checker=Draft7Validator.FORMAT_CHECKER).validate(payload)
    return payload


def test_official_schema_identity_and_negative_control() -> None:
    assert hashlib.sha256(SCHEMA.read_bytes()).hexdigest() == (
        "ad6db49878699b091f3eeb765b6e29e92a34bad4da88664d000c923b549c3a25"
    )
    schema = json.loads(SCHEMA.read_bytes())
    assert schema["$schema"] == "http://json-schema.org/draft-07/schema#"
    assert not Draft7Validator(schema).is_valid({"version": "2.1.0", "runs": [], "secret": "x"})


def test_registered_rule_levels_and_logical_locations(tmp_path: Path) -> None:
    source = _source(tmp_path, "sample.odt")
    report = Report(kind=ReportKind.ODF, subject="ignored display", _sources=(source,))
    report.raise_(rules.META001, location=Location("meta/title", "meta.xml"))
    report.raise_(rules.TABLE003, location=Location.named("content", "table", "north/south"))
    report.raise_(rules.HEADING005)
    run = _render([report], tmp_path)["runs"][0]
    descriptors = run["tool"]["driver"]["rules"]
    assert [entry["id"] for entry in descriptors] == [
        rules.HEADING005.id,
        rules.META001.id,
        rules.TABLE003.id,
    ]
    assert [item["level"] for item in run["results"]] == ["error", "warning", "note"]
    for result in run["results"]:
        assert descriptors[result["ruleIndex"]]["id"] == result["ruleId"]
        assert "region" not in result["locations"][0]["physicalLocation"]
    first = run["results"][0]
    assert "remedy" not in first["properties"]
    assert first["locations"][0]["properties"] == {"packageMember": "meta.xml"}
    assert first["locations"][0]["logicalLocations"] == [{"fullyQualifiedName": "meta/title"}]
    assert "logicalLocations" not in run["results"][2]["locations"][0]


def test_artifact_uris_distinguish_duplicate_names_and_escape_reserved_characters(
    tmp_path: Path,
) -> None:
    first = _source(tmp_path, "a folder/report #1.odt")
    second = _source(tmp_path, "other/report #1.odt")
    report = Report(
        kind=ReportKind.FIDELITY, subject="nonsense label: not a filename", _sources=(first, second)
    )
    report.raise_(rules.FIDELITY003)
    run = _render([report], tmp_path)["runs"][0]
    assert run["artifacts"] == [
        {"location": {"uri": "a%20folder/report%20%231.odt"}},
        {"location": {"uri": "other/report%20%231.odt"}},
    ]
    assert [
        loc["physicalLocation"]["artifactLocation"]["index"]
        for loc in run["results"][0]["locations"]
    ] == [0, 1]


def test_multiple_reports_share_artifact_identity(tmp_path: Path) -> None:
    source = _source(tmp_path, "sample.pdf")
    reports = [Report(kind=ReportKind.PDF, subject="x", _sources=(source,)) for _ in range(2)]
    for report in reports:
        report.raise_(rules.PDF002)
    run = _render(reports, tmp_path)["runs"][0]
    assert len(run["artifacts"]) == 1
    assert len(run["results"]) == 2


def test_package_and_flat_findings_have_equivalent_logical_locations(tmp_path: Path) -> None:
    variant = Variant(body='<draw:frame draw:name="portrait"><draw:image/></draw:frame>')
    reports = []
    for name, make in (("package", make_package), ("flat", make_flat)):
        directory = tmp_path / name
        directory.mkdir()
        source = make(directory, "text", variant)
        report = audit_odf(source)
        assert report.sources == (source,)
        reports.append(report)
    results = _render(reports, tmp_path)["runs"][0]["results"]
    graphics = [result for result in results if result["ruleId"] == rules.GRAPHIC001.id]
    assert len(graphics) == 2
    assert (
        graphics[0]["locations"][0]["logicalLocations"]
        == graphics[1]["locations"][0]["logicalLocations"]
    )


def test_sarif_excludes_arbitrary_content_paths_and_credentials(tmp_path: Path) -> None:
    source = _source(tmp_path, "sample.odb")
    connection = "postgres://alice:super-secret@database/private"
    report = Report[object](
        kind=ReportKind.ODF,
        subject=str(source),
        _sources=(source,),
        facts=(DocumentMetadata(description=connection),),
    )
    report.raise_(rules.META001, f"{connection} at {source}", details={})
    rendered = render_sarif([report], source_root=tmp_path)
    assert connection not in rendered
    assert "super-secret" not in rendered
    assert str(tmp_path) not in rendered
    assert str(source) not in rendered
    assert json.loads(rendered)["runs"][0]["results"][0]["message"]["text"] == rules.META001.title


@pytest.mark.parametrize(
    "label",
    [
        "/Users/alice/secret",
        "content/frame[name=/tmp/secret]",
        "content/frame[name=https%3A%2F%2Fu%3Ap%40host%2F]",
    ],
)
def test_unsafe_logical_labels_are_rejected(tmp_path: Path, label: str) -> None:
    report = Report(kind=ReportKind.ODF, subject="x", _sources=(_source(tmp_path, "x.odt"),))
    with pytest.raises((PlanError, InvalidOption)):  # noqa: PT012  Either path construction or SARIF privacy validation rejects the label.
        report.raise_(rules.GRAPHIC001, location=Location(label))
        _render([report], tmp_path)


def test_sources_outside_root_and_symlink_escape_are_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = _source(tmp_path, "outside.odt")
    link = root / "escape.odt"
    link.symlink_to(outside)
    for source in (outside, link):
        report = Report(kind=ReportKind.ODF, subject="x", _sources=(source,))
        with pytest.raises(InvalidOption, match="within the source root"):
            _render([report], root)


def test_missing_root_source_identity_and_unregistered_rules_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(InvalidOption, match="explicit source root"):
        preflight_sarif_root(None)
    with pytest.raises(InvalidOption, match="explicit source identities"):
        _render([Report(kind=ReportKind.ODF, subject="sample.odt")], tmp_path)
    report = Report(kind=ReportKind.ODF, subject="x", _sources=(_source(tmp_path, "x.odt"),))
    report.findings.append(
        Finding(Rule("UNKNOWN", Severity.ERROR, "x", mapping_contract("UnknownDetails", {})), "x")
    )
    with pytest.raises(InvalidOption, match="registered rules"):
        _render([report], tmp_path)


def test_missing_source_is_private_and_empty_report_is_valid(tmp_path: Path) -> None:
    source = tmp_path / "missing-secret.odt"
    report = Report(kind=ReportKind.ODF, subject="x", _sources=(source,))
    with pytest.raises(IoFailure, match=r"^SARIF source identity cannot be resolved\.$"):
        _render([report], tmp_path)
    assert _render([], tmp_path)["runs"][0]["results"] == []


def test_sarif_uses_approved_paths_without_reopening_removed_input(tmp_path: Path) -> None:
    source = make_flat(tmp_path, "text")
    options = SarifRequest(tmp_path)
    result = audit(source, sarif=options)
    source.unlink()
    assert result.representation is not None
    assert result.representation.payload is not None
    (run,) = json.loads(result.representation.payload)["runs"]
    assert run["artifacts"] == [{"location": {"uri": source.name}}]


def test_sarif_refuses_a_source_replaced_after_preflight(tmp_path: Path) -> None:
    source = make_flat(tmp_path, "text")
    archived = tmp_path / "original.fodt"

    def replace_before_capture(event):
        if (event.step, event.state) == (Step.AUDIT_DOCUMENT, StepState.RUNNING):
            source.rename(archived)
            source.write_bytes(archived.read_bytes())

    result = audit(source, sarif=SarifRequest(tmp_path), observer=replace_before_capture)
    assert result.outcome_kind == "usage-error"
    assert result.failures[0].failure is not None
    assert "identity changed after preflight" in result.failures[0].failure.message
    assert result.representation is not None
    assert result.representation.payload is not None
    log = json.loads(result.representation.payload)
    assert log["runs"][0]["results"] == []


def test_verapdf_report_keeps_pdf_identity_independent_of_display_subject(tmp_path: Path) -> None:
    source = _source(tmp_path, "actual.pdf")
    executable = stub(tmp_path, report_for(report_xml(compliant=False), source), status=1)
    report, result = check_pdfua(source, subject="safe label", executable=executable)
    assert result is not None
    assert report.sources == (source,)
    run = _render([report], tmp_path)["runs"][0]
    assert run["artifacts"] == [{"location": {"uri": "actual.pdf"}}]
    assert run["results"][0]["ruleId"] == rules.PDFUA001.id


def test_root_must_be_directory_and_in_root_aliases_share_identity(tmp_path: Path) -> None:
    source = _source(tmp_path, "original.odt")
    with pytest.raises(InvalidOption, match="existing directory"):
        _render([], source)
    link = tmp_path / "alias.odt"
    link.symlink_to(source)
    report = Report(kind=ReportKind.FIDELITY, subject="x", _sources=(source, link))
    report.raise_(rules.FIDELITY003)
    run = _render([report], tmp_path)["runs"][0]
    assert len(run["artifacts"]) == 1
    assert all(
        location["physicalLocation"]["artifactLocation"]["index"] == 0
        for location in run["results"][0]["locations"]
    )


def test_sarif_refuses_a_rule_impostor_with_a_registered_id(tmp_path: Path) -> None:
    source = _source(tmp_path, "source.odt")
    impostor = Rule(
        rules.META001.id, Severity.INFO, "Impostor", mapping_contract("ImpostorDetails", {})
    )
    report = Report(kind=ReportKind.ODF, subject=source.name, _sources=(source,))
    report.findings.append(Finding(impostor, "Untrusted severity"))
    with pytest.raises(InvalidOption, match="registered rules"):
        _render([report], tmp_path)


def test_distinct_source_identity_lookups_use_the_preflight_index(tmp_path) -> None:
    comparisons = 0

    class CountingLookup:
        def __init__(self, path: Path) -> None:
            self.path = path

        def __hash__(self) -> int:
            return hash(self.path)

        def __eq__(self, other: object) -> bool:
            nonlocal comparisons
            comparisons += 1
            return self.path == other

    paths = [tmp_path / f"source-{index}" for index in range(32)]
    for path in paths:
        path.write_bytes(b"inventory member")
    admitted = preflight_sarif(paths, tmp_path)
    for path in paths:
        assert admitted.source(cast(Path, CountingLookup(path))).requested == path
    assert comparisons <= len(paths)
