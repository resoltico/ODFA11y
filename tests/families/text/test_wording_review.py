# SPDX-License-Identifier: AGPL-3.0-only
"""Occurrence context and advisory evidence from authored Writer documents."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from lxml import html

from odfa11y.api import Plan, Profile, audit, run, verify_evidence
from odfa11y.families.text import wording
from tests.fixtures.documents import Variant, make_flat

LINK = '<text:a xlink:href="https://example.invalid/parking" xlink:type="simple">{}</text:a>'
FRAME = (
    '<draw:frame draw:name="Map" text:anchor-type="as-char" svg:width="0.5cm" svg:height="0.5cm">'
    "<draw:image><office:binary-data>"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAASUVORK5CYII="
    "</office:binary-data></draw:image>{}</draw:frame>"
)


def _writer(tmp_path: Path, content: str) -> Path:
    style = (
        '<style:style style:name="Body" style:family="paragraph">'
        '<style:text-properties fo:language="en" fo:country="GB"/></style:style>'
    )
    styled = content.replace("<text:p>", '<text:p text:style-name="Body">')
    return make_flat(
        tmp_path,
        "text",
        Variant(body=f"<office:text>{styled}</office:text>", automatic_styles=style),
    )


@pytest.mark.parametrize(
    ("title", "label", "expected"),
    [
        ("Image", "Click here.", {"GRAPHIC006", "LINK004"}),
        ("Parking entrance at the greenhouse", "Download the parking map", set()),
        ("", "", {"GRAPHIC001", "LINK003"}),
        ("Parking entrance at the greenhouse", "click here", {"LINK004"}),
    ],
)
def test_wording_is_advisory_for_generic_authored_text(
    tmp_path: Path,
    title: str,
    label: str,
    expected: set[str],
) -> None:
    graphic = FRAME.format(f"<svg:title>{title}</svg:title>" if title else "")
    source = _writer(
        tmp_path,
        f"<text:p>Download the accessible parking map: {LINK.format(label)}</text:p>"
        f"<text:p>Meet by the greenhouse. {graphic}</text:p>",
    )
    review_rules = {"GRAPHIC001", "GRAPHIC006", "LINK003", "LINK004"}
    findings = {
        finding.rule_id: finding
        for finding in audit(source).reports[0].findings
        if finding.rule_id in review_rules
    }
    assert findings.keys() == expected
    if "LINK004" in findings:
        assert findings["LINK004"].severity == "info"
        assert findings["LINK004"].details == {
            "wording": [label],
            "paragraph": "Download the accessible parking map:",
        }
    if "GRAPHIC006" in findings:
        assert findings["GRAPHIC006"].severity == "info"
        assert findings["GRAPHIC006"].details == {
            "wording": ["Image"],
            "paragraph": "Meet by the greenhouse.",
        }


def test_two_late_links_in_one_paragraph_keep_their_own_context(tmp_path: Path) -> None:
    fill = "👩‍🦽" * 150
    link = LINK.format("click here")
    source = _writer(
        tmp_path,
        f"<text:p>{fill} <text:span>Get the accessible parking map: {link}</text:span> "
        f"Open the PDF. {fill} Read the bus timetable: {link} Check weekend departures. "
        f"{fill}</text:p>",
    )
    bundle = tmp_path / "evidence"
    record = run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    findings = [
        item
        for report in audit(source).reports
        for item in report.findings
        if item.rule_id == "LINK004"
    ]
    assert len(findings) == 2
    assert findings[0].location != findings[1].location
    for item, before, after in zip(
        findings,
        ("Get the accessible parking map:", "Read the bus timetable:"),
        ("Open the PDF.", "Check weekend departures."),
        strict=True,
    ):
        excerpt = item.details["paragraph"]
        assert isinstance(excerpt, str)
        assert f"{before} … {after}" in excerpt
        assert len(excerpt) <= 239
        assert "👩" not in excerpt.replace("👩‍🦽", "")
        assert "🦽" not in excerpt.replace("👩‍🦽", "")
        assert any(before in question.text for question in record.human_review)
    assert verify_evidence(bundle).run_format == "passed"


def test_link_context_segments_single_paragraph_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    segment = "Parking map and weekend departures:"
    link = LINK.format("click here")
    source = _writer(tmp_path, f"<text:p>{f'{segment} {link} ' * 200}</text:p>")
    original = wording.iter_graphemes
    segmented = 0

    def count(value: str) -> Iterator[str]:
        nonlocal segmented
        segmented += len(value)
        yield from original(value)

    monkeypatch.setattr(wording, "iter_graphemes", count)
    findings = audit(source).reports[0].findings
    assert sum(item.rule_id == "LINK004" for item in findings) == 200
    assert segmented == 200 * len(segment)


@pytest.mark.parametrize("links", [63, 64, 65])
def test_context_overflow_covers_each_rule_and_report_position(tmp_path: Path, links: int) -> None:
    graphic = FRAME.format("<svg:title>Image</svg:title>")
    link = LINK.format("click here")
    source = _writer(
        tmp_path,
        f"<text:p>{graphic}</text:p>"
        + "".join(f"<text:p>Parking map {index}: {link}</text:p>" for index in range(links - 1))
        + "<text:p>Last map &lt;img src=secret&gt; /private/review-canary/map.txt: "
        + f"{link}</text:p>",
    )
    bundle = tmp_path / "evidence"
    record = run(source, Plan.for_source(source), bundle, profile=Profile.SOURCE)
    contexts = [
        item
        for item in record.human_review
        if item.artifact == "source" and item.key.startswith("context.")
    ]
    assert len(contexts) == 64 + int(links > 63)
    assert sum(item.key.endswith(".LINK004") for item in contexts) == 63
    overflow = [item for item in contexts if item.key.startswith("context.remaining.")]
    if links > 63:
        sealed = json.loads((bundle / "run.json").read_text())
        (stage,) = [item for item in sealed["stages"] if item["name"] == "audit-source"]
        findings = stage["outcome"]["report"]["findings"]
        positions = [
            index for index, item in enumerate(findings, 1) if item["rule_id"] == "LINK004"
        ][63:]
        (group,) = overflow
        assert group.key == f"context.remaining.LINK004.{positions[0]}.{positions[-1]}.{links - 63}"
        assert f"positions run from {positions[0]} to {positions[-1]}" in group.text
        assert "every occurrence" in group.text
        assert group.id in verify_evidence(bundle).questions
        tree = html.parse(str(bundle / "REVIEW.html"))
        (question,) = tree.xpath(f'//li[@id="{group.id}"]')
        assert question.xpath("ancestor::details") == []
        rows = question.xpath("./ul/li")
        assert [int(item.get("data-position")) for item in rows] == positions
        wording = str(rows[-1].xpath("string()"))
        assert "Last map <img src=secret>" in wording
        assert "<path>/map.txt" in wording
        assert "/private/review-canary/" not in wording
        assert not question.xpath(".//img | .//script")
        assert question.xpath(".//a/@href") == [
            f"#finding-audit-source.{position}.LINK004" for position in positions
        ]
    else:
        assert overflow == []
