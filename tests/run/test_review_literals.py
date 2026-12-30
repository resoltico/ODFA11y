# SPDX-License-Identifier: AGPL-3.0-only
"""Check review rendering independently against observed records and the admitted inventory."""

import json
from dataclasses import replace
from html import escape
from importlib import import_module
from importlib.resources import files
from urllib.parse import unquote, urlsplit

import pytest
from lxml import html

from odfa11y import Plan, Profile, ToolFailure, run, verify_evidence
from odfa11y.evidence.manifest import inspect_bundle
from odfa11y.evidence.redact import Redactor
from odfa11y.evidence.review_sheet import render_review
from odfa11y.run.ledger import ArtifactEntry, ArtifactRole
from odfa11y.run.record import Trace
from odfa11y.run.review_plan import project_review
from odfa11y.run.verification import read_run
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
    assert document.xpath('//*[@id="stage-validate-pdf"]/td/text()')[:2] == [
        "skipped",
        "unmeasured",
    ]
    assert document.xpath('//*[@id="stage-validate-pdf"]//bdi/text()') == [
        "The selected profile does not require this stage."
    ]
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


@pytest.mark.parametrize("compliant", [True, False])
def test_review_records_the_validator_gate_independently_of_completion(tmp_path, compliant) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "bundle"
    native = replace(native_fakes(), validate=lambda pdf, **_: validation_result(pdf, compliant))
    run(source, Plan.for_source(source), bundle, profile=Profile.PRODUCTION, native_tools=native)
    document = html.parse(str(bundle / "REVIEW.html"))
    row = document.xpath('//*[@id="stage-validate-pdf"]/td')
    assert [item.text for item in row[:2]] == ["completed", "passed" if compliant else "failed"]
    assert ("PDF/UA conformance was not established" in row[2].text_content()) is not compliant
    assert document.xpath('//*[@id="artifacts"]//a[@href="verapdf.xml"]')
    assert document.xpath('//*[@id="artifacts"]//a[@href="remediated.pdf"]')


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
