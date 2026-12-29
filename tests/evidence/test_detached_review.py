# SPDX-License-Identifier: AGPL-3.0-only
"""Review binding and format/completeness checks are independent of file hashes."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

import odfa11y as api
from odfa11y.errors import PackageError
from odfa11y.evidence.manifest import write_manifest
from odfa11y.progress import ProgressEvent, Step, StepState
from tests.fixtures.documents import Variant, make_flat
from tests.fixtures.native import native_fakes, validation_result
from tests.fixtures.schema import assert_record_schema, read_schema
from tests.fixtures.verapdf import report_xml
from tests.fixtures.writer import make_minimal_odt


@pytest.fixture
def production(tmp_path: Path) -> Path:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "evidence"
    run = api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    assert run.outcome_kind == "passed"
    return bundle


def rewrite_manifest(bundle: Path) -> None:
    (bundle / "manifest.json").unlink()
    names = [path.relative_to(bundle).as_posix() for path in bundle.rglob("*") if path.is_file()]
    write_manifest(bundle, names)


def review_document(result: api.VerificationResult) -> dict[str, object]:
    return {
        "schema_version": 1,
        "manifest_sha256": result.manifest_sha256,
        "artifact_sha256": result.artifact_sha256,
        "policy": "production-1",
        "reviewer": "Example review operator",
        "reviewed_at": "2026-12-29T12:00:00Z",
        "decision": "approve",
        "rationale": "Synthetic workflow test covering the observed questions.",
        "answers": dict.fromkeys(result.questions, "accept"),
        "contract": "artifact-review-2026-12-schema-diagnostics",
        "exceptions": {item.id: "Reviewed the advisory." for item in result.advisories},
    }


def test_selected_review_can_approve_or_reject_only_its_exact_bundle(production: Path) -> None:
    initial = api.verify_evidence(production)
    assert initial.outcome_kind == "passed"
    assert initial.integrity == initial.run_format == initial.completeness == "passed"
    assert initial.disposition == "incomplete"
    original_manifest = (production / "manifest.json").read_bytes()
    assert initial.manifest_sha256 == hashlib.sha256(original_manifest).hexdigest()
    approval = production.parent / "approval.json"
    refusal = production.parent / "refusal.json"
    authored = review_document(initial)
    approval.write_text(json.dumps(authored), encoding="utf-8")
    refusal.write_text(json.dumps(authored | {"decision": "reject"}), encoding="utf-8")
    accepted = api.verify_evidence(production, review=approval)
    assert_record_schema(accepted)
    assert accepted.disposition == "eligible"
    assert accepted.reviewer_identity == "declared"
    assert accepted.review_binding == "passed"
    assert api.verify_evidence(production, review=refusal).disposition == "blocked"
    assert (production / "manifest.json").read_bytes() == original_manifest

    (production / "remediated.pdf").write_bytes(b"other document at the same path")
    rewrite_manifest(production)
    unsupported = api.verify_evidence(production, review=approval)
    assert unsupported.integrity == "passed"
    assert unsupported.completeness == "failed"
    assert unsupported.review_binding == "unmeasured"
    assert unsupported.disposition == "incomplete"


def test_manifest_byte_only_change_invalidates_prior_review(production: Path) -> None:
    initial = api.verify_evidence(production)
    approval = production.parent / "approval.json"
    approval.write_text(json.dumps(review_document(initial)), encoding="utf-8")
    assert api.verify_evidence(production, review=approval).disposition == "eligible"
    path = production / "manifest.json"
    path.write_bytes(path.read_bytes() + b"\n")
    verified = api.verify_evidence(production, review=approval)
    assert verified.integrity == "passed"
    assert verified.completeness == "passed"
    assert verified.review_binding == "failed"


@pytest.mark.parametrize(
    ("name", "former", "expected"),
    [
        ("run", "assurance-2026-12-observations", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-context-review", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-evidence-review", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-invocation-provenance", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-validator-stdout", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-native-version-probes", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-validator-artifact-binding", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-validator-findings", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-sealed-ledger", "Generate a fresh evidence bundle"),
        ("run", "assurance-2026-12-validator-counts", "Generate a fresh evidence bundle"),
        ("review", "artifact-review-2026-12-observations", "Record a new detached review"),
        ("review", "artifact-review-2026-12-context-review", "Record a new detached review"),
        ("review", "artifact-review-2026-12-evidence-review", "Record a new detached review"),
        ("review", "artifact-review-2026-12-invocation-provenance", "Record a new detached review"),
        ("review", "artifact-review-2026-12-validator-stdout", "Record a new detached review"),
        ("review", "artifact-review-2026-12-native-version-probes", "Record a new detached review"),
        (
            "review",
            "artifact-review-2026-12-validator-artifact-binding",
            "Record a new detached review",
        ),
        ("review", "artifact-review-2026-12-validator-findings", "Record a new detached review"),
        ("review", "artifact-review-2026-12-sealed-ledger", "Record a new detached review"),
        ("review", "artifact-review-2026-12-validator-counts", "Record a new detached review"),
    ],
)
def test_context_review_cutover_refuses_both_contract_directions(
    production: Path,
    name: str,
    former: str,
    expected: str,
) -> None:
    schema = json.loads(json.dumps(read_schema(name)))
    review = production.parent / "review.json"
    if name == "run":
        path = production / "run.json"
        current = json.loads(path.read_text(encoding="utf-8"))
    else:
        path = review
        current = review_document(api.verify_evidence(production))
    Draft202012Validator(schema).validate(current)
    retired = current | {"contract": former}
    old_contract_errors = list(Draft202012Validator(schema).iter_errors(retired))
    assert [list(error.path) for error in old_contract_errors] == [["contract"]]
    schema["properties"]["contract"]["enum"] = [former]
    errors = list(Draft202012Validator(schema).iter_errors(current))
    assert [list(error.path) for error in errors] == [["contract"]]
    path.write_text(json.dumps(retired), encoding="utf-8")
    if name == "run":
        rewrite_manifest(production)
    result = api.verify_evidence(production, review=review if name == "review" else None)
    assert result.integrity == "passed"
    assert result.disposition == "incomplete"
    assert (result.run_format if name == "run" else result.review_binding) == "failed"
    assert expected in result.problems[0]


@pytest.mark.parametrize("filename", ["run.json", "remediated.pdf", "verapdf.xml"])
def test_a_matching_manifest_cannot_excuse_missing_run_artifacts(production: Path, filename: str):
    (production / filename).unlink()
    rewrite_manifest(production)
    result = api.verify_evidence(production)
    assert result.integrity == "passed"
    assert result.outcome_kind == "errors"
    assert result.disposition == "incomplete"
    assert filename in result.problems[0] or "inventory disagrees" in result.problems[0]


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ({"policy": "retired-policy"}, "supported format"),
        ({"answers": {}}, "complete question set"),
        ({"schema_version": 0}, "supported format"),
        ({"reviewed_at": "2026-12-29"}, "UTC timestamp"),
    ],
)
def test_incomplete_or_incompatible_review_refuses(
    production: Path,
    updates: dict[str, object],
    expected: str,
) -> None:
    review = production.parent / "select.json"
    document = review_document(api.verify_evidence(production))
    review.write_text(json.dumps(document | updates), encoding="utf-8")
    result = api.verify_evidence(production, review=review)
    assert result.review_binding == "failed"
    assert expected in result.problems[0]
    assert result.disposition == "incomplete"


def test_resealed_valid_schema_with_contradictory_validation_refuses(production: Path) -> None:
    path = production / "run.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    (validation,) = [stage for stage in run["stages"] if stage["name"] == "validate-pdf"]
    validation["outcome"]["returncode"] = 1
    path.write_text(json.dumps(run), encoding="utf-8")
    rewrite_manifest(production)
    result = api.verify_evidence(production)
    assert result.integrity == result.run_format == "passed"
    assert result.completeness == "failed"
    assert "exit status contradicts" in result.problems[0]


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("report-digest", "different validator report digest"),
        ("candidate-digest", "different candidate PDF digest"),
        ("wrong-candidate", "requested PDF job"),
        ("wrong-size", "requested PDF job"),
        ("profile", "requested ua1 profile"),
        ("model", "validation-model does not match"),
        ("noncompliant", "contradicts the report verdict"),
    ],
)
def test_saved_validation_must_match_exact_candidate_and_record(
    production: Path, failure: str, message: str
) -> None:
    run_path = production / "run.json"
    run = json.loads(run_path.read_text(encoding="utf-8"))
    candidate = production / "remediated.pdf"
    report = production / "verapdf.xml"
    (binding,) = [row["outcome"] for row in run["stages"] if row["name"] == "validate-pdf"]
    assert binding["candidate_sha256"] == hashlib.sha256(candidate.read_bytes()).hexdigest()
    assert binding["report_sha256"] == hashlib.sha256(report.read_bytes()).hexdigest()
    assert api.verify_evidence(production).completeness == "passed"
    if failure == "candidate-digest":
        original = candidate.read_bytes()
        assert original.endswith(b"\n")
        candidate.write_bytes(original[:-1] + b" ")
    else:
        name = "different.pdf" if failure == "wrong-candidate" else "remediated.pdf"
        size = candidate.stat().st_size + int(failure == "wrong-size")
        xml = report_xml(compliant=failure != "noncompliant").replace(
            '<item size="0"><name>fixture.pdf</name></item>',
            f'<item size="{size}"><name>{name}</name></item>',
        )
        if failure == "model":
            xml = xml.replace(
                'id="validation-model" version="9.9.9"', 'id="validation-model" version="9.9.8"'
            )
        if failure == "profile":
            xml = xml.replace(
                "PDF/UA-1 validation profile", "PDF/UA-2 + Tagged PDF validation profile"
            )
        report.write_text(xml, encoding="utf-8")
        if failure != "report-digest":
            binding["report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
            run_path.write_text(json.dumps(run), encoding="utf-8")
    rewrite_manifest(production)
    refused = api.verify_evidence(production)
    assert refused.integrity == refused.run_format == "passed"
    assert refused.completeness == "failed"
    assert refused.outcome_kind == "errors"
    assert message in refused.problems[0]


@pytest.fixture
def noncompliant(tmp_path: Path) -> Path:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "evidence"
    native = replace(native_fakes(), validate=lambda pdf, **_kwargs: validation_result(pdf, False))
    result = api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native,
    )
    assert result.outcome_kind == "errors"
    return bundle


def test_complete_noncompliance_evidence_remains_verifiable_and_blocked(noncompliant: Path) -> None:
    verified = api.verify_evidence(noncompliant)
    assert verified.integrity == verified.run_format == verified.completeness == "passed"
    assert verified.disposition == "blocked"


@pytest.mark.parametrize(
    ("field", "conflict"),
    [
        ("specification", "Different specification"),
        ("clause", "99.99"),
        ("test_number", "99"),
        ("failed_checks", 99),
    ],
)
def test_failed_rule_details_must_match_retained_report(
    noncompliant: Path,
    field: str,
    conflict: str | int,
) -> None:
    run_path = noncompliant / "run.json"
    data = json.loads(run_path.read_text())
    (stage,) = [item["outcome"] for item in data["stages"] if item["name"] == "validate-pdf"]
    (finding,) = stage["failures"]
    assert finding[field] != conflict
    assert api.verify_evidence(noncompliant).completeness == "passed"
    finding[field] = conflict
    run_path.write_text(json.dumps(data))
    rewrite_manifest(noncompliant)
    verified = api.verify_evidence(noncompliant)
    assert verified.integrity == verified.run_format == "passed"
    assert verified.completeness == "failed"
    assert verified.outcome_kind == "errors"
    assert "matching findings" in verified.problems[0]


def test_validator_diagnostics_are_retained_in_xml_without_a_duplicate_ledger_copy(
    noncompliant: Path,
) -> None:
    data = json.loads((noncompliant / "run.json").read_text())
    (stage,) = [item["outcome"] for item in data["stages"] if item["name"] == "validate-pdf"]
    (finding,) = stage["failures"]
    assert set(finding) == {"specification", "clause", "test_number", "failed_checks"}
    assert "<context>root/a</context>" in (noncompliant / "verapdf.xml").read_text()
    assert api.verify_evidence(noncompliant).completeness == "passed"


def test_offline_verification_refuses_inconsistent_failed_checks_even_with_matching_facts(
    noncompliant: Path,
) -> None:
    xml = noncompliant / "verapdf.xml"
    original = xml.read_bytes()
    changed = original.replace(b'failedChecks="4"', b'failedChecks="0"')
    assert changed != original
    xml.write_bytes(changed)
    run_path = noncompliant / "run.json"
    data = json.loads(run_path.read_text())
    (stage,) = [item["outcome"] for item in data["stages"] if item["name"] == "validate-pdf"]
    stage["report_sha256"] = hashlib.sha256(changed).hexdigest()
    (finding,) = stage["failures"]
    finding["failed_checks"] = 0
    run_path.write_text(json.dumps(data))
    rewrite_manifest(noncompliant)
    refused = api.verify_evidence(noncompliant)
    assert refused.integrity == refused.run_format == "passed"
    assert refused.completeness == "failed"
    assert refused.outcome_kind == "errors"
    assert "inconsistent failedChecks" in refused.problems[0]


def test_publication_refuses_candidate_bytes_changed_after_validation(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "evidence"
    native = native_fakes()
    exports = []

    def export(source, destination, settings):
        exports.append(destination)
        return native.export(source, destination, settings)

    def observe(event: ProgressEvent) -> None:
        if (event.step, event.state) == (Step.PUBLISH_EVIDENCE, StepState.RUNNING):
            raw = exports[-1]
            candidate = raw.parent.parent / raw.name
            candidate.write_bytes(candidate.read_bytes() + b"\n")

    with pytest.raises(PackageError, match=r"remediated\.pdf.*producer's digest"):
        api.run(
            source,
            api.Plan.for_source(source),
            bundle,
            profile=api.Profile.PRODUCTION,
            native_tools=replace(native, export=export),
            observer=observe,
        )
    assert not bundle.exists()


def test_only_individually_bound_advisories_can_be_excepted(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", features={"with_plain_email": True})
    bundle = tmp_path / "evidence"
    api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    observed = api.verify_evidence(bundle)
    assert observed.advisories
    data = review_document(observed)
    review = tmp_path / "review.json"

    review.write_text(json.dumps({**data, "exceptions": {}}))
    assert api.verify_evidence(bundle, review=review).disposition == "incomplete"

    review.write_text(json.dumps({**data, "exceptions": {"foreign-warning": "reviewed"}}))
    assert api.verify_evidence(bundle, review=review).review_binding == "failed"

    review.write_text(json.dumps(data))
    assert api.verify_evidence(bundle, review=review).disposition == "eligible"


def test_detached_review_requires_the_exact_contrast_group(tmp_path: Path) -> None:
    styles = (
        '<style:style style:name="Pale" style:family="paragraph">'
        '<style:text-properties fo:color="#EEEEEE" fo:background-color="#FFFFFF" '
        'fo:font-size="12pt" fo:font-weight="normal" fo:language="en" fo:country="GB"/>'
        "</style:style>"
    )
    notices = '<text:p text:style-name="Pale">Volunteer notice.</text:p>' * 65
    source = make_flat(
        tmp_path,
        "text",
        Variant(body=f"<office:text>{notices}</office:text>", automatic_styles=styles),
    )
    bundle = tmp_path / "evidence"
    record = api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    assert record.outcome_kind == "passed"
    verified = api.verify_evidence(bundle)
    key = "source.contrast.remaining.65.65.1"
    assert key in verified.questions
    assert "candidate.contrast.remaining.65.65.1" in verified.questions

    approval = tmp_path / "review.json"
    review = review_document(verified)
    approval.write_text(json.dumps(review))
    assert api.verify_evidence(bundle, review=approval).disposition == "eligible"
    answers = dict.fromkeys(verified.questions, "accept")
    del answers[key]
    answers["source.contrast.remaining.65.66.2"] = "accept"
    approval.write_text(json.dumps(review | {"answers": answers}))
    failed = api.verify_evidence(bundle, review=approval)
    assert failed.review_binding == "failed"
    assert "complete question set" in failed.problems[0]
