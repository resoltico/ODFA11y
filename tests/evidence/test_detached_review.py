# SPDX-License-Identifier: AGPL-3.0-only
"""Review binding and format/completeness checks are independent of file hashes."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from lxml import html

from odfa11y import api
from odfa11y.application import detached
from odfa11y.cli import main
from odfa11y.errors import PackageError
from odfa11y.evidence.manifest import write_manifest
from odfa11y.progress import ProgressEvent, Step, StepState
from tests.fixtures.documents import Variant, make_flat
from tests.fixtures.native import native_fakes, validation_result
from tests.fixtures.schema import assert_cli_schema, assert_record_schema, read_schema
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
        "schema_version": 2,
        "manifest_sha256": result.manifest_sha256,
        "artifact_sha256": result.artifact_sha256,
        "policy": "production-2",
        "reviewer": "Example review operator",
        "reviewed_at": "2026-12-29T12:00:00Z",
        "decision": "approve",
        "rationale": "Synthetic workflow test covering the observed questions.",
        "answers": dict.fromkeys(result.questions, "accept"),
        "contract": "artifact-review-2026-12-explicit-decision",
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
        ("review", "artifact-review-2026-12-schema-diagnostics", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-observations", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-context-review", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-evidence-review", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-invocation-provenance", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-validator-stdout", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-native-version-probes", "Prepare a fresh review"),
        (
            "review",
            "artifact-review-2026-12-validator-artifact-binding",
            "Prepare a fresh review",
        ),
        ("review", "artifact-review-2026-12-validator-findings", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-sealed-ledger", "Prepare a fresh review"),
        ("review", "artifact-review-2026-12-validator-counts", "Prepare a fresh review"),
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
        ({"policy": "retired-policy"}, "review-malformed"),
        ({"answers": {}}, "review-question-unanswered"),
        ({"schema_version": 0}, "review-malformed"),
        ({"reviewer": 7}, "review-malformed"),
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
    assert [problem.code for problem in result.detached_problems] == [expected]
    assert result.review_binding == (
        "passed" if expected == "review-question-unanswered" else "failed"
    )
    assert result.disposition == "incomplete"


@pytest.mark.parametrize(
    ("field", "value", "code", "action", "identity"),
    [
        (
            "reviewer",
            "",
            "review-reviewer-blank",
            "Enter a nonblank reviewer name in the review.",
            "absent",
        ),
        (
            "reviewer",
            " ",
            "review-reviewer-blank",
            "Enter a nonblank reviewer name in the review.",
            "absent",
        ),
        (
            "rationale",
            "",
            "review-rationale-blank",
            "Explain the review decision in the rationale.",
            "declared",
        ),
        (
            "rationale",
            " ",
            "review-rationale-blank",
            "Explain the review decision in the rationale.",
            "declared",
        ),
        (
            "reviewed_at",
            "not a date",
            "review-timestamp-invalid",
            "Enter a valid UTC timestamp in the review.",
            "declared",
        ),
        (
            "reviewed_at",
            "2026-12-29T12:00:00",
            "review-timestamp-not-utc",
            "Enter the review time in UTC with Z or +00:00.",
            "declared",
        ),
        (
            "reviewed_at",
            "2026-12-29T12:00:00+01:00",
            "review-timestamp-not-utc",
            "Enter the review time in UTC with Z or +00:00.",
            "declared",
        ),
    ],
)
def test_bound_review_checks_assessor_fields_in_verify_and_finalize(
    production: Path,
    *,
    field: str,
    value: str,
    code: str,
    action: str,
    identity: str,
) -> None:
    record = review_document(api.verify_evidence(production)) | {field: value}
    final = production.parent / "review.json"
    final.write_text(json.dumps(record), encoding="utf-8")
    checked = api.verify_evidence(production, review=final)
    assert checked.review_binding == "passed"
    assert checked.review_assessment == "failed"
    assert checked.reviewer_identity == identity
    assert checked.disposition == "incomplete"
    assert checked.outcome_kind == "errors"
    (problem,) = checked.detached_problems
    assert problem.code == code
    assert checked.reason == problem.message
    assert checked.remedy is not None
    assert checked.remedy.detail == action

    draft = production.parent / "draft.json"
    api.prepare_review(production, draft)
    authored = json.loads(draft.read_bytes())
    for key in ("reviewer", "reviewed_at", "rationale", "decision", "answers", "exceptions"):
        authored[key] = record[key]
    draft.write_text(json.dumps(authored), encoding="utf-8")
    output = production.parent / "refused.json"
    with pytest.raises(PackageError) as error:
        api.finalize_review(production, draft, output)
    failure = assert_record_schema(api.invocation_failure(error.value))["error"]
    assert isinstance(failure, dict)
    assert failure["code"] == code
    assert failure["action"] == action
    assert not output.exists()


@pytest.mark.parametrize("mismatched", ["manifest_sha256", "artifact_sha256"])
def test_review_binding_precedes_assessor_validation(production: Path, mismatched: str) -> None:
    review = production.parent / "review.json"
    record = review_document(api.verify_evidence(production))
    record.update({mismatched: "0" * 64, "reviewer": " ", "reviewed_at": "not a date"})
    review.write_text(json.dumps(record), encoding="utf-8")
    observed = api.verify_evidence(production, review=review)
    assert observed.review_binding == "failed"
    assert observed.review_assessment == "unmeasured"
    assert observed.reviewer_identity == "absent"
    assert [problem.code for problem in observed.detached_problems] == ["review-binding"]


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


def test_invalid_assessor_fields_do_not_replace_an_automated_block(noncompliant: Path) -> None:
    initial = api.verify_evidence(noncompliant)
    review = noncompliant.parent / "review.json"
    record = review_document(initial) | {"reviewed_at": "not a date"}
    review.write_text(json.dumps(record), encoding="utf-8")
    checked = api.verify_evidence(noncompliant, review=review)
    assert checked.disposition == initial.disposition == "blocked"
    assert checked.reason == initial.reason
    assert checked.remedy == initial.remedy
    assert checked.review_binding == "passed"
    assert checked.review_assessment == "failed"
    assert checked.reviewer_identity == "declared"
    assert [problem.code for problem in checked.detached_problems] == ["review-timestamp-invalid"]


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
    source = make_flat(
        tmp_path,
        "text",
        Variant(
            body="<office:text><text:p>Contact first@example.com.</text:p>"
            "<text:p>Contact second@example.com.</text:p></office:text>"
        ),
    )
    bundle = tmp_path / "evidence"
    api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    observed = api.verify_evidence(bundle)
    admissible = (
        "audit-remediated.1.LANG001",
        "audit-remediated.2.LANG001",
        "audit-remediated.4.LINK001",
        "audit-remediated.5.LINK001",
    )
    assert observed.required_advisories == admissible
    assert tuple(sorted(item.id for item in observed.advisories)) == admissible
    document = html.parse(str(bundle / "REVIEW.html"))
    assert document.xpath("//main/section/@id")[:3] == ["artifacts", "checklist", "findings"]
    anchors = document.xpath("//@id")
    assert len(anchors) == len(set(anchors))
    for identifier in admissible:
        rows = document.xpath(f'//*[@id="checklist"]//li[@id="{identifier}"]')
        (row,) = rows
        assert row.xpath("./small/code/text()") == [identifier]
        assert row.xpath("./strong/text()") == ["Required warning exception"]
        assert row.xpath("./a/@href") == [f"#finding-{identifier}"]
        assert document.xpath(f'//*[@id="findings"]//li[@id="finding-{identifier}"]')
        assert not row.xpath("ancestor::details")
    draft = tmp_path / "draft.json"
    api.prepare_review(bundle, draft)
    parsed_draft = json.loads(draft.read_bytes())
    assert parsed_draft["exceptions"] == dict.fromkeys(admissible)
    lines = {line.rstrip(",") for line in draft.read_text(encoding="utf-8").splitlines()}
    for identifier in admissible:
        assert f'    "{identifier}": null' in lines
    data = review_document(observed)
    review = tmp_path / "review.json"

    review.write_text(json.dumps({**data, "exceptions": {}}))
    refused = api.verify_evidence(bundle, review=review)
    assert refused.disposition == "incomplete"
    (problem,) = refused.detached_problems
    assert problem.code == "review-exception-unanswered"
    assert problem.assessment is not None
    assert problem.assessment.missing_advisories == admissible
    assert refused.remedy is not None
    assert "record their exceptions" in (refused.remedy.detail or "")

    review.write_text(json.dumps({**data, "exceptions": {"foreign-warning": "reviewed"}}))
    refused = api.verify_evidence(bundle, review=review)
    assert refused.review_assessment == "failed"
    (problem,) = refused.detached_problems
    assert problem.code == "review-exception-invalid"
    assert problem.assessment is not None
    assert problem.assessment.unknown_advisories == ("foreign-warning",)
    assert problem.assessment.missing_advisories == admissible

    for blank in ("", " "):
        exceptions = dict.fromkeys(admissible, "Reviewed the advisory.") | {admissible[0]: blank}
        review.write_text(json.dumps(data | {"exceptions": exceptions}))
        refused = api.verify_evidence(bundle, review=review)
        assert refused.review_binding == "passed"
        assert refused.review_assessment == "failed"
        (problem,) = refused.detached_problems
        assert problem.code == "review-exception-invalid"
        assert problem.assessment is not None
        assert problem.assessment.advisories_without_rationale == admissible[:1]
        assert problem.assessment.missing_advisories == ()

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
    document = html.parse(str(bundle / "REVIEW.html"))
    assert document.xpath(f'//*[@id="{key}"]//li/@data-position') == ["65"]
    assert not document.xpath(f'//*[@id="{key}"]/ancestor::details')

    approval = tmp_path / "review.json"
    review = review_document(verified)
    approval.write_text(json.dumps(review))
    assert api.verify_evidence(bundle, review=approval).disposition == "eligible"
    answers = dict.fromkeys(verified.questions, "accept")
    del answers[key]
    answers["source.contrast.remaining.65.66.2"] = "accept"
    approval.write_text(json.dumps(review | {"answers": answers}))
    failed = api.verify_evidence(bundle, review=approval)
    assert failed.review_binding == "passed"
    assert failed.review_assessment == "failed"
    (problem,) = failed.detached_problems
    assert problem.code == "review-question-unknown"
    assert problem.assessment is not None
    assert problem.assessment.unknown_questions == ("source.contrast.remaining.65.66.2",)
    assert problem.assessment.missing_questions == (key,)


@pytest.mark.parametrize("unknown", [False, True])
def test_review_draft_and_final_assessment_publish_the_same_exact_ids(
    production: Path, capsys, unknown: bool
) -> None:
    draft = production.parent / "draft.json"
    final = production.parent / "review.json"
    api.prepare_review(production, draft)
    supplied = json.loads(draft.read_bytes())
    recorded = review_document(api.verify_evidence(production))
    answers = dict.fromkeys(supplied["answers"], "accept")
    del answers["pdf.usability"]
    supplied.update(
        reviewer=recorded["reviewer"],
        reviewed_at=recorded["reviewed_at"],
        decision=recorded["decision"],
        rationale=recorded["rationale"],
        answers=answers,
        exceptions=recorded["exceptions"],
    )
    if unknown:
        supplied["answers"] = answers | {"foreign.question": None}
        recorded["answers"] = answers | {"foreign.question": "accept"}
    else:
        recorded["answers"] = answers
    draft.write_text(json.dumps(supplied), encoding="utf-8")
    assert (
        main([
            "--json",
            "evidence",
            "finalize-review",
            str(production),
            str(draft),
            "--output",
            str(final),
        ])
        == 2
    )
    response = assert_cli_schema(capsys.readouterr().out)
    failure = response["failure"]
    assert failure["code"] == (
        "review-question-unknown" if unknown else "review-question-unanswered"
    )
    expected_ids = {
        "missing_questions": ["pdf.usability"],
        "unknown_questions": ["foreign.question"] if unknown else [],
        "rejected_questions": [],
        "missing_advisories": [],
        "unknown_advisories": [],
        "disallowed_advisories": [],
        "advisories_without_rationale": [],
    }
    assert failure["assessment"] == expected_ids
    assert not final.exists()
    with pytest.raises(PackageError) as error:
        api.finalize_review(production, draft, final)
    invocation = assert_record_schema(api.invocation_failure(error.value))
    assert invocation["schema_version"] == 4
    recorded_error = invocation["error"]
    assert isinstance(recorded_error, dict)
    expected_failure = dict(recorded_error)
    assert expected_failure.pop("outcome_kind") == response["outcome_kind"] == "errors"
    assert expected_failure == failure

    final.write_text(json.dumps(recorded), encoding="utf-8")
    assert main(["--json", "evidence", "verify", str(production), "--review", str(final)]) == 2
    verified = assert_cli_schema(capsys.readouterr().out)["payload"]
    (problem,) = verified["detached_problems"]
    assert verified["review_binding"] == "passed"
    assert verified["review_assessment"] == "failed"
    assert problem["code"] == failure["code"]
    assert problem["assessment"] == failure["assessment"]
    assert verified["remedy"]["detail"] == failure["action"]


def test_multi_defect_review_has_one_assessment(tmp_path: Path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", features={"with_plain_email": True})
    bundle = tmp_path / "evidence"
    run = api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    assert run.outcome_kind == "passed"
    original = api.verify_evidence(bundle)
    assert "pdf.usability" in original.questions
    assert original.advisories

    draft = tmp_path / "draft.json"
    assert api.prepare_review(bundle, draft).state == "published"
    template = json.loads(draft.read_bytes())
    expected_advisories = sorted(template["exceptions"])
    assert expected_advisories
    invalid = {
        "decision": "approve",
        "reviewer": " ",
        "reviewed_at": "private invalid timestamp",
        "rationale": " ",
        "answers": {},
        "exceptions": {},
    }
    draft.write_text(json.dumps(template | invalid), encoding="utf-8")
    final = tmp_path / "final.json"
    final.write_text(json.dumps(review_document(original) | invalid), encoding="utf-8")
    output = tmp_path / "must-not-write.json"
    verify = ["evidence", "verify", str(bundle), "--review", str(final)]
    finalize = ["evidence", "finalize-review", str(bundle), str(draft), "--output", str(output)]

    assert main(["--json", *verify]) == 2
    observed = assert_cli_schema(capsys.readouterr().out)["payload"]
    assert observed["schema_version"] == 6
    assert observed["review_binding"] == "passed"
    assert observed["review_assessment"] == "failed"
    assert observed["reviewer_identity"] == "absent"
    assert observed["disposition"] == "incomplete"
    (problem,) = observed["detached_problems"]
    assert problem["code"] == "review-reviewer-blank"
    assert [(item["field"], item["code"]) for item in problem["field_problems"]] == [
        ("reviewer", "review-reviewer-blank"),
        ("reviewed_at", "review-timestamp-invalid"),
        ("rationale", "review-rationale-blank"),
    ]
    assert problem["assessment"]["missing_questions"] == sorted(original.questions)
    assert problem["assessment"]["missing_advisories"] == expected_advisories

    assert main(["--json", *finalize]) == 2
    failure = assert_cli_schema(capsys.readouterr().out)["failure"]
    for key in ("code", "action", "assessment", "field_problems"):
        assert failure[key] == problem[key]
    assert not output.exists()
    _assert_multi_defect_text(verify, capsys, stderr=False)
    _assert_multi_defect_text(finalize, capsys, stderr=True)
    assert not output.exists()


def _assert_multi_defect_text(arguments: list[str], capsys, *, stderr: bool) -> None:
    assert main(arguments) == 2
    captured = capsys.readouterr()
    displayed = " ".join((captured.err if stderr else captured.out).split())
    assert displayed.count("The bound review has no declared reviewer.") == 1
    assert "missing or invalid timestamp" in displayed
    assert "blank rationale" in displayed
    assert "Unanswered questions" in displayed
    assert "Advisories without exceptions" in displayed
    assert "private invalid timestamp" not in displayed


def test_detached_authoring_requires_an_explicit_decision_on_current_bytes(
    production: Path,
) -> None:
    root = production.parent
    draft, final = root / "draft.json", root / "final.json"
    original = {path: path.read_bytes() for path in production.iterdir() if path.is_file()}
    assert api.prepare_review(production, draft).state == "published"
    assert api.verify_evidence(production, review=draft).review_binding != "passed"
    value = json.loads(draft.read_bytes())
    Draft202012Validator(read_schema("review-draft")).validate(value)
    assert value["answers"]
    assert all(answer is None for answer in value["answers"].values())
    assert all(value[key] is None for key in ("reviewer", "reviewed_at", "rationale", "decision"))
    assert {item["id"] for item in value["questions"]} == set(value["answers"])
    with pytest.raises(PackageError, match="explicitly"):
        api.finalize_review(production, draft, final)
    assert not final.exists()

    value.update(
        reviewer="Synthetic reviewer",
        reviewed_at="2026-12-29T12:00:00Z",
        rationale="A decisive blocker is sufficient for a rejection.",
        decision="reject",
    )
    draft.write_text(json.dumps(value), encoding="utf-8")
    assert api.finalize_review(production, draft, final).state == "published"
    decision = json.loads(final.read_bytes())
    assert decision["answers"] == decision["exceptions"] == {}
    result = api.verify_evidence(production, review=final)
    assert result.disposition == "blocked"
    assert result.review_binding == result.review_assessment == "passed"
    assert result.outcome_kind == "errors"

    value["decision"] = "approve"
    draft.write_text(json.dumps(value), encoding="utf-8")
    approval = root / "approval.json"
    with pytest.raises(PackageError, match="every required question"):
        api.finalize_review(production, draft, approval)
    assert not approval.exists()

    value["answers"] = dict.fromkeys(value["answers"], "accept")
    value["exceptions"] = dict.fromkeys(value["exceptions"], "Reviewed in this test.")
    draft.write_text(json.dumps(value), encoding="utf-8")
    assert api.finalize_review(production, draft, approval).state == "published"
    assert api.verify_evidence(production, review=approval).disposition == "eligible"
    assert all(path.read_bytes() == data for path, data in original.items())
    path = production / "manifest.json"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(PackageError, match="does not bind"):
        api.finalize_review(production, draft, root / "new.json")


def test_requested_review_and_attachment_are_assessed_independently(
    production: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = production.parent
    approval, declaration, report = (
        root / "approval.json",
        root / "attachment.json",
        root / "report",
    )
    approved = review_document(api.verify_evidence(production))
    approval.write_text(json.dumps(approved), encoding="utf-8")
    report.write_bytes(b"Invented external validator observation")
    receipt = api.prepare_attachment(
        production,
        report,
        declaration,
        tool="External reader",
        scope="Synthetic",
        privacy="No private data",
    )
    assert receipt.state == "published"
    valid = api.verify_evidence(
        production, review=approval, external_validator=(declaration, report)
    )
    assert valid.disposition == "eligible"
    assert valid.review_binding == valid.attachment_binding == "passed"
    assert valid.remedy is None

    report.write_bytes(b"Changed bytes")
    failed = api.verify_evidence(
        production, review=approval, external_validator=(declaration, report)
    )
    assert failed.review_binding == failed.review_assessment == "passed"
    assert failed.attachment_binding == "failed"
    assert failed.disposition == "incomplete"
    assert failed.outcome_kind == "errors"
    (problem,) = failed.detached_problems
    assert problem.code == "attachment-binding"
    assert failed.reason == problem.message
    assert failed.remedy is not None
    assert failed.remedy.detail == problem.action
    assert "prepare a matching attachment declaration" in (failed.remedy.detail or "")
    command = [
        "evidence",
        "verify",
        str(production),
        "--review",
        str(approval),
        "--external-validator",
        str(declaration),
        str(report),
    ]
    assert main(command) == 2
    observed = " ".join(capsys.readouterr().out.split())
    assert "Distribution incomplete. The external report declaration does not bind" in observed
    assert "prepare a matching attachment declaration" in observed
    assert "A detached review of the exact candidate PDF is required." not in observed
    assert main(["--json", *command]) == 2
    response = assert_cli_schema(capsys.readouterr().out)
    expected_payload = failed.as_dict()
    assert expected_payload.pop("outcome_kind") == response["outcome_kind"] == "errors"
    assert response["payload"] == expected_payload

    absent = api.verify_evidence(production, external_validator=(declaration, report))
    assert absent.review_binding == absent.review_assessment == "unmeasured"
    assert absent.reason == failed.reason
    assert absent.remedy == failed.remedy

    approval.write_text(json.dumps(approved | {"decision": "reject", "answers": {}}))
    failed = api.verify_evidence(
        production, review=approval, external_validator=(declaration, report)
    )
    assert failed.disposition == "blocked"
    assert failed.attachment_binding == "failed"
    assert failed.review_assessment == "passed"
    assert "reviewer rejected" in failed.reason
    assert failed.remedy is not None
    assert failed.remedy.action == "resolve-rejected-review"

    approval.write_text(json.dumps(approved | {"reviewer": " "}), encoding="utf-8")
    failed = api.verify_evidence(
        production, review=approval, external_validator=(declaration, report)
    )
    assert failed.disposition == "incomplete"
    assert failed.review_binding == "passed"
    assert failed.review_assessment == failed.attachment_binding == "failed"
    assert failed.reviewer_identity == "absent"
    assert [problem.code for problem in failed.detached_problems] == [
        "attachment-binding",
        "review-reviewer-blank",
    ]
    assert failed.reason == failed.detached_problems[1].message

    approval.write_text("{", encoding="utf-8")
    failed = api.verify_evidence(
        production, review=approval, external_validator=(declaration, report)
    )
    assert failed.attachment_binding == failed.review_binding == "failed"
    assert [problem.code for problem in failed.detached_problems] == [
        "attachment-binding",
        "review-unreadable",
    ]
    assert failed.reason == "Cannot read bounded, unambiguous detached review JSON."
    assert failed.remedy is not None
    assert failed.remedy.action == "repair-review"


def test_attachment_failure_does_not_replace_an_automated_block(noncompliant: Path) -> None:
    declaration = noncompliant.parent / "declaration.json"
    report = noncompliant.parent / "report"
    report.write_bytes(b"Invented external validator observation")
    api.prepare_attachment(
        noncompliant,
        report,
        declaration,
        tool="External reader",
        scope="Synthetic",
        privacy="No private data",
    )
    initial = api.verify_evidence(noncompliant)
    report.write_bytes(b"Changed bytes")
    failed = api.verify_evidence(noncompliant, external_validator=(declaration, report))
    assert failed.disposition == initial.disposition == "blocked"
    assert failed.reason == initial.reason
    assert failed.remedy == initial.remedy
    assert failed.attachment_binding == "failed"
    assert failed.outcome_kind == "errors"


def test_attachment_verification_refuses_nonscalar_declarations(production: Path) -> None:
    report = production.parent / "report"
    report.write_bytes(b"Invented report")
    declaration = production.parent / "attachment.json"
    api.prepare_attachment(
        production,
        report,
        declaration,
        tool="Example",
        scope="Synthetic",
        privacy="No private data",
    )
    value = json.loads(declaration.read_bytes())
    value["tool"] = "\ud800"
    declaration.write_text(json.dumps(value), encoding="utf-8")
    result = api.verify_evidence(production, external_validator=(declaration, report))
    assert result.attachment_binding == "failed"
    assert result.external_validator is None
    assert [problem.code for problem in result.detached_problems] == ["attachment-invalid"]


def test_prepare_refuses_impossible_final_or_draft_size(production: Path, monkeypatch) -> None:
    output = production.parent / "draft.json"
    with monkeypatch.context() as changes:
        changes.setattr(detached, "MAX_REVIEW_BYTES", 80)
        with pytest.raises(PackageError, match="reader limit"):
            api.prepare_review(production, output)
    monkeypatch.setattr(detached, "MAX_DRAFT_BYTES", 80)
    with pytest.raises(PackageError, match="reader limit"):
        api.prepare_review(production, output)
    assert not output.exists()


def test_blocked_source_without_pdf_gives_the_same_next_step(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="")
    original = source.read_bytes()
    bundle = tmp_path / "evidence"
    api.run(source, api.Plan.for_source(source), bundle, profile=api.Profile.SOURCE)
    verified = api.verify_evidence(bundle)
    assert verified.artifact_sha256 is None
    assert verified.outcome_kind == "passed"
    assert verified.disposition == "blocked"
    assert verified.reason_code == "gate-blocked"
    assert verified.reason == "Candidate audit did not pass its automated gate."
    assert verified.remedy is not None
    assert verified.remedy.action == "resolve-run-blocker"
    assert verified.recorded_readiness is not None
    assert verified.recorded_readiness.stage == "audit-remediated"
    output = tmp_path / "draft.json"
    with pytest.raises(PackageError, match=verified.reason) as failure:
        api.prepare_review(bundle, output)
    assert failure.value.as_record().code == "evidence-not-ready"
    assert failure.value.as_record().remedy == verified.remedy
    assert not output.exists()
    html_report = html.parse(str(bundle / "REVIEW.html"))
    assert html_report.xpath('//*[@id="readiness"]/following-sibling::p[1]/text()') == [
        verified.reason
    ]
    assert html_report.xpath('//*[@id="readiness"]/following-sibling::p[2]/strong/text()') == [
        "Next step"
    ]
    assert "Resolve the recorded blocker" in html_report.xpath(
        'string(//*[@id="readiness"]/following-sibling::p[2])'
    )
    assert html_report.xpath("//main/section/@id")[:3] == ["findings", "checklist", "artifacts"]
    assert source.read_bytes() == original


def test_prepare_checks_minimum_completion_at_the_indented_byte_limit(
    production: Path, monkeypatch
) -> None:
    initial = production.parent / "initial.json"
    api.prepare_review(production, initial)
    draft = json.loads(initial.read_bytes())
    complete = draft | {
        "reviewer": "x",
        "reviewed_at": "20000101T00Z",
        "decision": "approve",
        "rationale": "x",
        "answers": dict.fromkeys(draft["answers"], "accept"),
        "exceptions": dict.fromkeys(draft["exceptions"], "x"),
    }
    encoded = json.dumps(complete, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    limit = len(encoded.encode("utf-8"))
    assert initial.stat().st_size < limit
    monkeypatch.setattr(detached, "MAX_DRAFT_BYTES", limit - 1)
    output = production.parent / "bounded.json"
    with pytest.raises(PackageError, match="reader limit"):
        api.prepare_review(production, output)
    assert not output.exists()
    monkeypatch.setattr(detached, "MAX_DRAFT_BYTES", limit)
    assert api.prepare_review(production, output).published
    assert output.read_bytes() == initial.read_bytes()


def test_edited_crlf_unicode_draft_has_an_exact_byte_limit(production: Path) -> None:
    draft = production.parent / "draft.json"
    api.prepare_review(production, draft)
    value = json.loads(draft.read_bytes())
    value.update(
        reviewer="Építész",
        reviewed_at="2026-12-29T12:00:00Z",
        decision="approve",
        rationale="Maßstab und 履歴 geprüft.",
        answers=dict.fromkeys(value["answers"], "accept"),
        exceptions=dict.fromkeys(value["exceptions"], "Reviewed."),
    )
    crlf = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").replace("\n", "\r\n")
    encoded = crlf.encode("utf-8")
    assert len(encoded) > len(crlf)
    assert len(encoded) < 8 * 1024 * 1024
    exact_limit = encoded.ljust(8 * 1024 * 1024, b" ")
    draft.write_bytes(exact_limit)
    final = production.parent / "accepted.json"
    assert api.finalize_review(production, draft, final).published
    assert api.verify_evidence(production, review=final).disposition == "eligible"
    assert json.loads(final.read_bytes())["reviewer"] == "Építész"
    final_payload = final.read_bytes().ljust(512 * 1024, b" ")
    final.write_bytes(final_payload)
    assert api.verify_evidence(production, review=final).disposition == "eligible"
    final.write_bytes(final_payload + b" ")
    rejected = api.verify_evidence(production, review=final)
    assert rejected.review_binding == "failed"
    assert rejected.detached_problems[0].code == "review-unreadable"
    draft.write_bytes(exact_limit + b" ")
    refused = production.parent / "refused.json"
    with pytest.raises(PackageError, match="bounded"):
        api.finalize_review(production, draft, refused)
    assert not refused.exists()


def test_detached_destinations_cannot_alias_input_or_bundle(production: Path) -> None:
    with pytest.raises(api.OutputOccupied, match="outside"):
        api.prepare_review(production, production / "subdir" / "draft.json")
    report = production.parent / "report.txt"
    report.write_bytes(b"Keep me")
    with pytest.raises(api.OutputOccupied):
        api.prepare_attachment(
            production, report, report, tool="Example", scope="Local", privacy="Synthetic"
        )
    assert report.read_bytes() == b"Keep me"
    assert api.verify_evidence(production).completeness == "passed"


def test_rejected_answer_is_reported_before_missing_exception(production: Path) -> None:
    review = production.parent / "contradiction.json"
    record = review_document(api.verify_evidence(production))
    question = api.verify_evidence(production).questions[0]
    review.write_text(json.dumps(record | {"answers": {question: "reject"}, "exceptions": {}}))
    failed = api.verify_evidence(production, review=review)
    assert failed.review_binding == "passed"
    assert failed.review_assessment == "failed"
    assert [problem.code for problem in failed.detached_problems] == ["review-contradiction"]
