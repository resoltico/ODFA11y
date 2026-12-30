# SPDX-License-Identifier: AGPL-3.0-only
"""Independent checks of the remediation facts carried by sealed runs."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from odfa11y import api
from odfa11y.cli import main
from odfa11y.errors import PackageError
from odfa11y.odf import NS, OdfDocument, Part
from odfa11y.odf import schema as schema_owner
from odfa11y.odf.schema import MeasuredSchema, UnavailableSchema, measure_schema
from odfa11y.plans.model import UnansweredDecision
from odfa11y.remediate.candidate import Candidate
from odfa11y.remediate.schema_assurance import (
    CompletedSchemaCheck,
    SchemaTransition,
    SkippedSchemaCheck,
)
from odfa11y.targets import TargetPath
from tests.evidence.test_detached_review import rewrite_manifest
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import cli_payload, read_schema
from tests.fixtures.writer import make_minimal_odt


def _stage(record):
    return next(row for row in record["stages"] if row["name"] == "remediate")


@pytest.mark.parametrize("mode", ["applied", "unchanged", "unanswered", "declined"])
def test_source_run_records_edit_and_unanswered_facts(tmp_path: Path, capsys, mode: str) -> None:
    source = make_minimal_odt(tmp_path / "first.odt")
    plan = tmp_path / "reviewed.toml"
    header = plan_header(source) + '\n[decisions."document.metadata"]\n'
    answer = 'title = "Invented reviewed title"\n'
    if mode == "unchanged":
        plan.write_text(header + answer)
        first = tmp_path / "first"
        api.run(source, plan, first, profile=api.Profile.SOURCE)
        source = first / "remediated.odt"
        header = plan_header(source) + '\n[decisions."document.metadata"]\n'
    plan.write_text(header + (f"{mode} = true\n" if mode in {"unanswered", "declined"} else answer))
    bundle = tmp_path / "bundle"
    assert (
        main([
            "--json",
            "run",
            str(source),
            "--plan",
            str(plan),
            "--output-dir",
            str(bundle),
            "--profile",
            "source",
        ])
        == 0
    )
    observed = _stage(cli_payload(capsys.readouterr().out)["record"])["remediation"]
    sealed = _stage(json.loads((bundle / "run.json").read_text()))["outcome"]
    assert sealed["kind"] == "remediation"
    evidence = sealed["observation"]
    assert evidence["schema"]["new_count"] == 0
    assert observed["schema"]["status"] == observed["outcome_kind"] == "passed"
    assert evidence["violations"] == []
    review = (bundle / "REVIEW.html").read_text()
    if mode in {"unanswered", "declined"}:
        assert evidence["edits"] == []
        [entry] = evidence["unanswered"]
        assert entry == {
            "kind_id": "document.metadata",
            "target": None,
            "declined": mode == "declined",
            "stale": False,
        }
        assert observed["unanswered"][0]["declined"] == entry["declined"]
        assert f"{mode.title()} <bdi>document.metadata</bdi>" in review
    else:
        assert evidence["unanswered"] == []
        [edit] = evidence["edits"]
        assert edit == {
            "kind_id": "document.metadata",
            "decision_target": None,
            "target": "title",
            "status": mode,
            "count": int(mode == "applied"),
            "attempted": True,
        }
        assert observed["outcomes"][0]["status"] == mode
        assert "<h3>Remediation outcomes</h3><ul>" in review
        assert f"<bdi>document.metadata</bdi> at <bdi>title</bdi> · {mode.title()}" in review
    assert api.verify_evidence(bundle).completeness == "passed"
    if mode == "applied":
        path = bundle / "run.json"
        record = json.loads(path.read_text())
        _stage(record)["outcome"]["observation"]["edits"][0]["status"] = "failed"
        Draft202012Validator(read_schema("run")).validate(record)
        path.write_text(json.dumps(record))
        rewrite_manifest(bundle)
        result = api.verify_evidence(bundle)
        assert result.integrity == result.run_format == "passed"
        assert result.completeness == "failed"
        assert "failed edit" in result.problems[0]


def test_materialization_failure_retains_the_completed_guard_observation(
    tmp_path: Path, monkeypatch
) -> None:
    source = make_minimal_odt(tmp_path / "first.odt")
    plan = tmp_path / "reviewed.toml"
    plan.write_text(plan_header(source) + '\n[decisions."document.metadata"]\ntitle = "Reviewed"\n')
    bundle = tmp_path / "bundle"

    def fail(_candidate, _path):
        raise OSError(5, "Candidate write failed")

    monkeypatch.setattr(Candidate, "materialize", fail)
    result = api.run(source, plan, bundle, profile=api.Profile.SOURCE)
    assert result.failed_stage is api.Stage.REMEDIATE
    assert result.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    stage = _stage(json.loads((bundle / "run.json").read_text()))["outcome"]
    assert stage["observation"]["edits"][0]["status"] == "applied"
    assert stage["observation"]["violations"] == []
    assert stage["materialization_failure"]["outcome_kind"] == "execution-failure"
    assert not (bundle / "remediated.odt").exists()
    verified = api.verify_evidence(bundle)
    assert verified.completeness == "passed"
    assert verified.disposition == "blocked"


@pytest.mark.parametrize(
    ("candidate", "new_count", "problem"),
    [
        (("1.4", 1, 0), 0, "regression total"),
        (("1.2", 0, 0), 0, "bundled edition"),
        (("1.4", 0, 1), 0, "counts are inconsistent"),
    ],
)
def test_impossible_schema_measurements_refuse_live_and_in_evidence(
    tmp_path: Path, candidate: tuple[str, int, int], new_count: int, problem: str
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    api.run(source, api.Plan.for_source(source), bundle, profile=api.Profile.SOURCE)
    record = json.loads((bundle / "run.json").read_text())
    measured = _stage(record)["outcome"]["observation"]["schema"]
    version, count, unlocated = candidate
    measured["candidate"] = {"version": version, "count": count, "unlocated": unlocated}
    measured["new_count"] = new_count
    with pytest.raises(PackageError, match=problem):
        SchemaTransition(
            MeasuredSchema("1.4", 0, 0),
            CompletedSchemaCheck(MeasuredSchema(version, count, unlocated), new_count),
        )
    if count == 1:
        _refuse_complete(bundle, record, problem)
    else:
        _refuse_record(bundle, record, problem)


@pytest.mark.parametrize(
    ("state", "status"),
    [
        (
            SchemaTransition(
                MeasuredSchema("1.4", 1, 0), CompletedSchemaCheck(MeasuredSchema("1.4", 1, 0), 0)
            ),
            "passed",
        ),
        (
            SchemaTransition(
                MeasuredSchema("1.4", 5, 0), CompletedSchemaCheck(MeasuredSchema("1.4", 2, 1), 1)
            ),
            "failed",
        ),
        (
            SchemaTransition(
                UnavailableSchema("1.2"), CompletedSchemaCheck(MeasuredSchema("1.4", 2, 0), 2)
            ),
            "failed",
        ),
        (
            SchemaTransition(
                UnavailableSchema("1.2"), SkippedSchemaCheck(UnavailableSchema("1.2"))
            ),
            "skipped",
        ),
        (SchemaTransition(MeasuredSchema("1.4", 1, 0), SkippedSchemaCheck(None)), "skipped"),
    ],
)
def test_schema_states_preserve_valid_measurements(state, status: str) -> None:
    assert state.change.status == status


def test_unavailable_source_cannot_account_for_any_candidate_violations() -> None:
    candidate = CompletedSchemaCheck(MeasuredSchema("1.4", 2, 0), 1)
    with pytest.raises(PackageError, match="regression total"):
        SchemaTransition(UnavailableSchema("1.2"), candidate)


@pytest.mark.parametrize(
    ("kind_id", "valid_target", "invalid_target"),
    [
        ("document.metadata", None, TargetPath("content/heading[1]")),
        ("heading.level", TargetPath("content/heading[99]"), None),
    ],
)
def test_unanswered_scope_is_shared_and_stale_target_still_verifies(
    tmp_path: Path, kind_id: str, valid_target: TargetPath | None, invalid_target: TargetPath | None
) -> None:
    kind = api.registered_kinds()[kind_id]
    with pytest.raises(api.PlanError, match="target scope"):
        UnansweredDecision(kind, invalid_target)
    source = make_minimal_odt(tmp_path / "source.odt")
    unanswered = UnansweredDecision(kind, valid_target)
    plan = replace(api.Plan.for_source(source), unanswered=(unanswered,))
    bundle = tmp_path / "bundle"
    api.run(source, plan, bundle, profile=api.Profile.SOURCE)
    assert api.verify_evidence(bundle).completeness == "passed"
    record = json.loads((bundle / "run.json").read_text())
    [pending] = _stage(record)["outcome"]["observation"]["unanswered"]
    assert pending["target"] == valid_target
    assert pending["stale"] == (valid_target is not None)
    pending["target"] = invalid_target
    _refuse_record(bundle, record, "target scope")


def test_source_with_unavailable_edition_has_a_verifiable_skipped_schema(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "old.odt", version="1.2")
    bundle = tmp_path / "bundle"
    result = api.run(source, api.Plan.for_source(source), bundle, profile=api.Profile.SOURCE)
    remediation = next(
        stage.remediation for stage in result.stages if stage.name is api.Stage.REMEDIATE
    )
    assert remediation is not None
    assert remediation.schema.status == "skipped"
    record = json.loads((bundle / "run.json").read_text())
    assert record["source_schema"] == {"version": "1.2", "count": None, "unlocated": None}
    assert _stage(record)["outcome"]["observation"]["schema"] == {
        "candidate": {"version": "1.2", "count": None, "unlocated": None},
        "new_count": None,
    }
    assert api.verify_evidence(bundle).completeness == "passed"


def test_candidate_schema_cannot_claim_a_measured_unavailable_source(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "old.odt", version="1.2")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source) + '\n[decisions."document.odf_version"]\nversion = "1.4"\n')
    bundle = tmp_path / "bundle"
    api.run(source, plan, bundle, profile=api.Profile.SOURCE)
    assert api.verify_evidence(bundle).completeness == "passed"
    path = bundle / "run.json"
    record = json.loads(path.read_text())
    measured = _stage(record)["outcome"]["observation"]["schema"]
    assert measured["candidate"]["version"] == "1.4"
    assert record["source_schema"]["count"] is None
    assert measured["new_count"] == measured["candidate"]["count"]
    record["source_schema"] = {"version": "1.4", "count": 0, "unlocated": 0}
    _refuse_complete(bundle, record, "recorded document edition")


@pytest.mark.parametrize("corruption", ["source-total", "candidate-edition", "missing-edition"])
def test_offline_schema_observations_must_match_independent_evidence(
    tmp_path: Path, corruption: str
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    api.run(source, api.Plan.for_source(source), bundle, profile=api.Profile.SOURCE)
    record = json.loads((bundle / "run.json").read_text())
    assert api.verify_evidence(bundle).completeness == "passed"
    if corruption == "source-total":
        record["source_schema"]["count"] += 1
        _refuse_complete(bundle, record, "schema count or availability disagrees")
    else:
        candidate = _stage(record)["outcome"]["observation"]["schema"]["candidate"]
        if corruption == "candidate-edition":
            candidate["version"] = "1.3"
            _refuse_complete(bundle, record, "retained ODF declaration")
        else:
            candidate["version"] = None
            _refuse_record(bundle, record, "published schema", wire_valid=False)


def test_run_and_standalone_schema_passes_are_scoped(tmp_path: Path, monkeypatch) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(
        plan_header(source) + '\n[decisions."document.metadata"]\ntitle = "Reviewed title"\n'
    )
    checks = []
    validate = schema_owner.validate

    def observe(document):
        title = document.tree(Part.META).findtext(".//dc:title", namespaces=NS)
        checks.append((id(document), title))
        return validate(document)

    monkeypatch.setattr(schema_owner, "validate", observe)
    bundle = tmp_path / "bundle"
    assert api.run(source, plan, bundle, profile=api.Profile.SOURCE).passed
    assert api.verify_evidence(bundle).completeness == "passed"
    [before, after] = checks
    assert before[0] == after[0]
    assert [before[1], after[1]] == ["Synthetic accessible document", "Reviewed title"]
    checks.clear()
    assert api.audit(source, schema=True).outcome_kind == api.OutcomeKind.PASSED
    assert len(checks) == 1
    checks.clear()
    assert api.publish_remediation(
        source, plan, output=api.FileTarget(tmp_path / "standalone.odt")
    ).published
    assert len(checks) == 2


def test_checkpoint_measurement_rejects_an_edited_model(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    document = OdfDocument.open(source)
    result = measure_schema(document)
    title = document.tree(Part.META).find(".//dc:title", namespaces=NS)
    assert title is not None
    title.text = "A different title"
    with pytest.raises(PackageError, match="different document checkpoint"):
        result.for_document(document)


def _refuse_complete(bundle: Path, record: dict, problem: str) -> None:
    candidate = bundle / "remediated.odt"
    before = candidate.read_bytes()
    Draft202012Validator(read_schema("run")).validate(record)
    (bundle / "run.json").write_text(json.dumps(record))
    rewrite_manifest(bundle)
    verified = api.verify_evidence(bundle)
    assert verified.integrity == verified.run_format == "passed"
    assert verified.completeness == "failed"
    assert problem in verified.problems[0]
    assert candidate.read_bytes() == before


def _refuse_record(bundle: Path, record: dict, problem: str, *, wire_valid: bool = True) -> None:
    candidate = bundle / "remediated.odt"
    before = candidate.read_bytes()
    assert Draft202012Validator(read_schema("run")).is_valid(record) is wire_valid
    (bundle / "run.json").write_text(json.dumps(record))
    rewrite_manifest(bundle)
    result = api.verify_evidence(bundle)
    assert result.integrity == "passed"
    assert result.run_format == "failed"
    assert result.completeness == "unmeasured"
    assert problem in result.problems[0]
    assert candidate.read_bytes() == before
