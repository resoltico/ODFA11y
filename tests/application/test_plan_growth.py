# SPDX-License-Identifier: AGPL-3.0-only
"""Operation-count controls for documented planning and style audit growth."""

from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.decisions import OpenDecision
from odfa11y.families.text.headings.audit import TextContentMeasurements
from odfa11y.odf.styles import StyleResolver
from tests.fixtures.documents import Variant, make_flat


@pytest.mark.parametrize("count", [100, 400])
def test_read_only_graphic_audit_indexes_styles_once_per_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    count: int,
) -> None:
    add = StyleResolver._add
    insertions = 0

    def counted(index, node) -> None:
        nonlocal insertions
        insertions += 1
        add(index, node)

    monkeypatch.setattr(StyleResolver, "_add", staticmethod(counted))
    automatic = "".join(
        f'<style:style style:name="Graphic{n}" style:family="graphic"/>' for n in range(count)
    )
    frames = "".join(
        f'<draw:frame draw:style-name="Graphic{n}" draw:name="F{n}">'
        f"<svg:title>Graphic {n}</svg:title><draw:image/></draw:frame>"
        for n in range(count)
    )
    source = make_flat(
        tmp_path,
        "text",
        Variant(
            body=f"<office:text><text:p>{frames}</text:p></office:text>", automatic_styles=automatic
        ),
    )
    (report,) = api.audit(source).reports
    assert any(
        isinstance(item, TextContentMeasurements) and item.graphic_count == count
        for item in report.facts
    )
    assert count <= insertions <= 3 * count + 10


@pytest.mark.parametrize("count", [250, 1000])
def test_heading_plans_do_not_repeatedly_search_all_decisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    count: int,
) -> None:
    original = OpenDecision.kind.fget
    calls = 0

    def counted(question):
        nonlocal calls
        calls += 1
        return original(question)

    monkeypatch.setattr(OpenDecision, "kind", property(counted))
    headings = "".join(
        f'<text:h text:outline-level="{1 if n % 2 == 0 else 3}">Heading {n}</text:h>'
        for n in range(count)
    )
    source = make_flat(tmp_path, "text", Variant(body=f"<office:text>{headings}</office:text>"))
    result = api.plan(source)
    assert result.template is not None
    assert (
        sum(question.kind.id == "heading.level" for question in result.report.decisions)
        == count // 2
    )
    assert calls <= 48 * count
