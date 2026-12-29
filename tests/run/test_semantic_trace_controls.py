# SPDX-License-Identifier: AGPL-3.0-only
"""Independent matching controls: a description cannot serve as its own identity key."""

from odfa11y.pdf.observed_semantics import PdfSemantic, PdfTable
from odfa11y.run.semantic_trace import (
    _associate,
    _SourceObject,
    _SourceTable,
    _trace_tables,
)


def test_swapped_figure_alternatives_fail_even_when_identity_and_count_match() -> None:
    source = (
        _SourceObject("content/frame[name=one]", "pixel-key-one", ("old one",)),
        _SourceObject("content/frame[name=two]", "pixel-key-two", ("old two",)),
    )
    candidate = [
        _SourceObject("content/frame[name=one]", "pixel-key-one", ("reviewed one",)),
        _SourceObject("content/frame[name=two]", "pixel-key-two", ("reviewed two",)),
    ]
    good = (
        PdfSemantic("pixel-key-one", ("reviewed one",), 1),
        PdfSemantic("pixel-key-two", ("reviewed two",), 1),
    )
    swapped = (
        PdfSemantic("pixel-key-one", ("reviewed two",), 1),
        PdfSemantic("pixel-key-two", ("reviewed one",), 1),
    )
    assert [row.state for row in _associate("figure", source, candidate, good)] == ["matched"] * 2
    assert [row.state for row in _associate("figure", source, candidate, swapped)] == [
        "mismatch"
    ] * 2


def test_identical_payloads_and_repeated_destinations_are_ambiguous() -> None:
    objects = [_SourceObject("content/one", "same", ("same",))] * 2
    observation = (PdfSemantic("same", ("same",), 1),)
    for kind in ("figure", "link"):
        trace = _associate(kind, tuple(objects), objects, observation)
        assert [row.state for row in trace] == ["ambiguous", "ambiguous"]


def test_swapped_column_header_association_is_detectable_with_identical_cell_text() -> None:
    grid = (("Name", "Stock"), ("Sample", "42"))
    source = (_SourceTable("table Content", grid, (True, True, False, False)),)
    swapped = (PdfTable(grid, (False, False, True, True), 1),)
    assert _trace_tables(source, source, swapped)[0].state == "mismatch"
