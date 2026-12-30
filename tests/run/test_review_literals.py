# SPDX-License-Identifier: AGPL-3.0-only
"""Check review rendering independently against observed records and the admitted inventory."""

import json
from dataclasses import replace
from html import escape
from importlib import import_module
from importlib.resources import files
from os import sep
from urllib.parse import unquote, urlsplit

import pytest
from lxml import html

from odfa11y.api import Plan, Profile, ToolFailure, run, verify_evidence
from odfa11y.errors import Remedy, RemedyAction
from odfa11y.evidence.manifest import inspect_bundle
from odfa11y.evidence.redact import Redactor
from odfa11y.evidence.review_sheet import render_review
from odfa11y.progress import Stage
from odfa11y.run.ledger import ArtifactEntry, ArtifactRole, FindingObservation
from odfa11y.run.record import FindingReference, Trace
from odfa11y.run.review_plan import Advisory, ReviewFinding, project_review
from odfa11y.run.verification import read_run
from odfa11y.status import Crashed
from tests.evidence.test_detached_review import rewrite_manifest
from tests.fixtures.native import native_fakes, validation_result
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize("injected", [False, True])
def test_review_source_context_is_redacted_and_literal(tmp_path, injected) -> None:
    value = (
        "`code` <img src=http://127.0.0.1:9/canary.png> **bold** "
        "[link](https://example.invalid/) &lt;value&gt; "
        "/private/review-canary/secret.txt"
        if injected
        else "Ordinary review value"
    )
    source = make_minimal_odt(tmp_path / "source.odt", title=escape(value, quote=False))
    bundle = tmp_path / "bundle"
    run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    document = html.parse(str(bundle / "REVIEW.html"))
    assert not document.xpath("//img | //script | //iframe | //form")
    assert len(document.xpath("//h1")) == 1
    assert document.xpath('//main[@id="main"]/@tabindex') == ["-1"]
    assert document.xpath("//body/a[1]/@href") == ["#main"]
    assert not document.xpath('//a[starts-with(@href, "http")]')
    context = str(document.xpath('string(//*[@id="source.title-context"]/bdi)'))
    if injected:
        assert "<img src=http://127.0.0.1:9/canary.png>" in context
        assert "**bold**" in context
        assert "&lt;value&gt;" in context
        assert "<path>/secret.txt" in context
        assert "/private/review-canary" not in context
    else:
        assert "Ordinary review value" in context
    assert verify_evidence(bundle).integrity == "passed"


def test_review_artifact_links_follow_admitted_roles_and_escape_components(tmp_path) -> None:
    source = tmp_path / "Orientation café 日.fodt"
    source.write_bytes(files("odfa11y").joinpath("examples/first-run.fodt").read_bytes())
    bundle = tmp_path / "bundle"
    result = run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    document = html.parse(str(bundle / "REVIEW.html"))
    assert document.xpath('//*[@id="artifacts"]//a/@href') == ["run.json", "remediated.fodt"]
    assert document.xpath('//*[@id="readiness"]/text()') == ["Distribution blocked when recorded"]
    assert document.xpath('//*[@id="readiness"]/following-sibling::p[1]/text()') == [
        "Candidate audit did not pass its automated gate."
    ]
    groups = document.xpath('//*[@id="stages"]/*[@role="group"]')
    assert [group.get("id") for group in groups] == [
        "stage-audit-source",
        "stage-export-source",
        "stage-remediate",
        "stage-audit-remediated",
        "stage-export-remediated",
        "stage-audit-pdf",
        "stage-validate-pdf",
        "stage-fidelity",
    ]
    for group in groups:
        assert group.xpath("./h3/@id") == [group.get("aria-labelledby")]
        assert group.get("tabindex") == "-1"
        assert group.xpath("./dl/div/dt/text()") == ["Completion", "Gate", "Recorded detail"]
    validator = groups[6]
    assert validator.xpath("./dl/div/dd/text()") == ["Skipped", "Unmeasured"]
    assert validator.xpath("./dl/div/dd/bdi/text()") == [
        "The selected profile does not require this stage."
    ]
    assert not document.xpath('//*[@id="stages"]//table')
    machine = verify_evidence(bundle)
    assert machine.integrity == machine.run_format == machine.completeness == "passed"
    expected = {item.id for item in result.human_review}
    assert set(document.xpath('//*[@id="checklist"]//li/@id')) == expected == set(machine.questions)
    assert not document.xpath('//*[@id="checklist"]//details')
    assert all(not href.startswith(("http", "/", "//")) for href in document.xpath("//a/@href"))

    manifest, problems = inspect_bundle(bundle)
    assert manifest is not None
    assert not problems
    ledger = read_run(bundle, manifest)
    unusual = "one space/é # % ' اسم.fodt"
    ledger = replace(
        ledger,
        artifacts=(
            ArtifactEntry(ArtifactRole.CANDIDATE, unusual),
            ArtifactEntry(ArtifactRole.CANDIDATE_PDF, "missing.pdf"),
        ),
    )
    projection = project_review(ledger, {unusual})
    projected = html.fromstring(render_review(projection, Redactor(())))
    (link,) = projected.xpath('//*[@id="artifacts"]//a')
    assert link.get("href") == "one%20space/%C3%A9%20%23%20%25%20%27%20%D8%A7%D8%B3%D9%85.fodt"
    assert unquote(urlsplit(link.get("href")).path) == unusual
    assert link.xpath("./bdi/text()") == [unusual]
    assert not projected.xpath('//*[@id="pdf-checks"]')


@pytest.mark.parametrize(
    "private_path",
    [
        r"C:\Users\zz-private-person-zz\Documents\no-such-tool",
        r"\\server\zz-private-person-zz\Documents\no-such-tool",
    ],
)
def test_review_redacts_tool_failures_before_html_escaping(tmp_path, private_path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"

    def refuse(*_args, **_kwargs):
        message = f"Executable not found: {private_path} | failed"
        raise ToolFailure(message)

    run(
        source, Plan.for_source(source), bundle, native_tools=replace(native_fakes(), export=refuse)
    )
    review = (bundle / "REVIEW.html").read_text(encoding="utf-8")
    assert "zz-private-person-zz" not in review
    assert "&lt;path&gt;/no-such-tool | failed" in review
    assert verify_evidence(bundle).integrity == "passed"


def test_review_does_not_rewrite_escaped_markup_during_sealing(tmp_path) -> None:
    source = make_minimal_odt(
        tmp_path / "source.odt", title=str(tmp_path / "nested" / "example.txt")
    )
    bundle = tmp_path / "bundle"
    run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    document = html.parse(str(bundle / "REVIEW.html"))
    assert not document.xpath("//path")
    text = document.xpath('string(//*[@id="source.title-context"]/bdi)')
    assert f"<source>{sep}nested{sep}example.txt" in text
    assert str(tmp_path) not in text
    assert verify_evidence(bundle).integrity == "passed"


def test_review_rendering_failure_cannot_seal_evidence(tmp_path, monkeypatch) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"

    def failed(*_args):
        message = "Synthetic renderer failure"
        raise RuntimeError(message)

    application = import_module("odfa11y.application.run")
    monkeypatch.setattr(application, "render_review", failed)
    with pytest.raises(RuntimeError, match="Synthetic renderer failure"):
        run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    assert not bundle.exists()
    assert sorted(tmp_path.iterdir()) == [source]


def test_sealed_stage_failures_use_the_portable_action_inventory(tmp_path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    calls = 0

    def failed(*_args):
        nonlocal calls
        message = "Synthetic renderer failure"
        calls += 1
        action = RemedyAction.CHOOSE_BATCH_ROOT if calls == 1 else RemedyAction.INSTALL_TOOL
        raise ToolFailure(message, remedy=Remedy(action))

    bundle = tmp_path / "bundle"
    record = run(
        source, Plan.for_source(source), bundle, native_tools=replace(native_fakes(), export=failed)
    )
    live = {}
    for stage in record.stages:
        if isinstance(stage.outcome, Crashed):
            remedy = stage.outcome.failure.remedy
            assert remedy is not None
            live[stage.name] = remedy.action
    assert live == {"export-source": "choose-batch-root", "export-remediated": "install-tool"}
    ledger = bundle / "run.json"
    wire = json.loads(ledger.read_bytes())
    failures = {
        row["name"]: row["outcome"]["failure"]
        for row in wire["stages"]
        if row["outcome"]["kind"] == "crashed"
    }
    assert failures["export-source"]["remedy"] is None
    assert failures["export-source"]["message"] == "Synthetic renderer failure"
    assert failures["export-remediated"]["remedy"]["action"] == "install-tool"
    assert verify_evidence(bundle).completeness == "passed"

    failures["export-source"]["remedy"] = {
        "action": "choose-batch-root",
        "target": None,
        "detail": None,
    }
    ledger.write_text(json.dumps(wire), encoding="utf-8")
    rewrite_manifest(bundle)
    verification = verify_evidence(bundle)
    assert verification.integrity == "passed"
    assert verification.run_format == "failed"
    assert verification.completeness == "unmeasured"


@pytest.mark.parametrize("compliant", [True, False])
def test_review_records_the_validator_gate_independently_of_completion(tmp_path, compliant) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    native = replace(native_fakes(), validate=lambda pdf, **_: validation_result(pdf, compliant))
    run(source, Plan.for_source(source), bundle, profile=Profile.PRODUCTION, native_tools=native)
    document = html.parse(str(bundle / "REVIEW.html"))
    row = document.xpath('//*[@id="stage-validate-pdf"]/dl/div/dd')
    assert [item.text for item in row[:2]] == ["Completed", "Accepted" if compliant else "Blocked"]
    assert ("PDF/UA conformance was not established" in row[2].text_content()) is not compliant
    assert document.xpath('//*[@id="artifacts"]//a[@href="verapdf.xml"]')
    assert document.xpath('//*[@id="artifacts"]//a[@href="remediated.pdf"]')


@pytest.mark.parametrize(
    ("title", "state", "position"),
    [("", "blocked", 2), ("Synthetic review title", "incomplete", 1)],
)
def test_reference_checklist_retains_warning_id_without_inviting_review(
    tmp_path, title, state, position
) -> None:
    source = make_minimal_odt(
        tmp_path / "source.odt", title=title, features={"with_plain_email": True}
    )
    bundle = tmp_path / "bundle"
    run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    verified = verify_evidence(bundle)
    identifier = f"audit-remediated.{position}.LINK001"
    assert verified.recorded_readiness is not None
    assert verified.recorded_readiness.state == state
    assert verified.required_advisories == (identifier,)
    document = html.parse(str(bundle / "REVIEW.html"))
    assert document.xpath('//*[@id="checklist-heading"]/text()') == ["Checklist reference"]
    assert "Warning occurrences for reference: 1." in document.xpath(
        'string(//*[@id="checklist"]/p[1])'
    )
    row = document.xpath(f'//*[@id="checklist"]//li[@id="{identifier}"]')
    (row,) = row
    assert row.xpath("./small/code/text()") == [identifier]
    assert row.xpath("./strong/text()") == ["Warning occurrence for reference"]
    assert row.xpath("./a/@href") == [f"#finding-{identifier}"]
    assert document.xpath(f'//*[@id="finding-{identifier}"]//a[@href="#{identifier}"]/text()') == [
        f"Warning reference at position {position}"
    ]
    assert "Required warning exception" not in document.getroot().text_content()
    assert "Explain the rationale" not in row.text_content()


def test_mismatched_trace_is_blocking_and_inconsistent_ledgers_are_refused(
    tmp_path, monkeypatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    staged = import_module("odfa11y.run.stages")
    monkeypatch.setattr(
        staged,
        "observe_trace",
        lambda *_: (
            Trace("link", "first link", "mismatch", "The description changed."),
            Trace("figure", "second figure", "missing", "No unique PDF object."),
        ),
    )
    result = run(
        source,
        Plan.for_source(source),
        bundle,
        profile=Profile.PRODUCTION,
        native_tools=native_fakes(),
    )
    assert result.failed_stage is not None
    assert result.failed_stage.value == "audit-pdf"
    assert {q.id for q in result.human_review if q.id.startswith("pdf.trace.")} == {"pdf.trace.2"}
    document = html.parse(str(bundle / "REVIEW.html"))
    assert document.xpath('//*[@id="trace-1"]/strong/text()') == ["Blocking mismatch"]
    assert document.xpath('//*[@id="pdf.trace.2"]/a/@href') == ["#trace-2"]
    assert verify_evidence(bundle).disposition == "blocked"
    path = bundle / "run.json"
    wire = json.loads(path.read_bytes())
    report = next(item for item in wire["stages"] if item["name"] == "audit-pdf")["outcome"][
        "report"
    ]
    report["findings"] = [item for item in report["findings"] if item["rule_id"] != "PDF029"]
    path.write_text(json.dumps(wire), encoding="utf-8")
    rewrite_manifest(bundle)
    verification = verify_evidence(bundle)
    assert verification.integrity == verification.run_format == "passed"
    assert verification.completeness == "failed"
    assert "trace mismatches disagree" in verification.problems[0]


@pytest.mark.parametrize("count", [1000, 4000])
def test_review_walks_large_finding_inventories_once_with_direct_links(tmp_path, count) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    manifest, problems = inspect_bundle(bundle)
    assert manifest is not None
    assert not problems
    projection = project_review(read_run(bundle, manifest), manifest.files.keys())
    stage = Stage.AUDIT_REMEDIATED
    warning = FindingObservation("LINK001", "Check the visible link.", None, {})
    refs = [FindingReference(stage, position, "LINK001") for position in range(1, count + 1)]
    visits = 0

    class TrackedFindings(tuple[ReviewFinding, ...]):
        def __iter__(self):
            nonlocal visits
            for value in super().__iter__():
                visits += 1
                yield value

    projected = replace(
        projection,
        findings=TrackedFindings(ReviewFinding(ref, warning) for ref in refs),
        advisories=tuple(
            Advisory(ref.id, "candidate", "LINK001", stage, ref.position) for ref in refs
        ),
        admissible_advisories=frozenset(ref.id for ref in refs),
    )
    document = html.fromstring(render_review(projected, Redactor(())))
    assert visits == count
    expected = [f"audit-remediated.{position}.LINK001" for position in range(1, count + 1)]
    assert (
        document.xpath('//*[@id="checklist"]//li[starts-with(@id, "audit-remediated.")]/@id')
        == expected
    )
    assert document.xpath(
        '//*[@id="checklist"]//a[starts-with(@href, "#finding-audit-remediated.")]/@href'
    ) == [f"#finding-{item}" for item in expected]
