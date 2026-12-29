# SPDX-License-Identifier: AGPL-3.0-only
"""Measure explicit solid styles on simple Writer paragraphs."""

import re
from collections.abc import Mapping

from odfa11y.concepts import visible_words
from odfa11y.contrast import RGB, Contrast, ContrastMeasurements, UnmeasuredContrast, measure
from odfa11y.errors import DocumentRefusal
from odfa11y.families.text.flow import text_nodes
from odfa11y.families.text.language.effective import BLOCKS, effective_text_properties
from odfa11y.odf import OdfDocument, Part, qn
from odfa11y.report import Report
from odfa11y.rules import registry as rules

_COLOUR = re.compile(r"#[a-fA-F0-9]{6}")
_POINTS = re.compile(r"([0-9]{1,4}(?:\.[0-9]{1,6})?)pt")


def _rgb(value: str) -> RGB | None:
    if _COLOUR.fullmatch(value) is None:
        return None
    return int(value[1:3], 16) / 255, int(value[3:5], 16) / 255, int(value[5:7], 16) / 255


def _measure_style(location: str, props: Mapping[str, str]) -> Contrast:
    foreground = _rgb(props.get(qn("fo", "color"), ""))
    background = _rgb(props.get(qn("fo", "background-color"), ""))
    points = _POINTS.fullmatch(props.get(qn("fo", "font-size"), ""))
    weight = props.get(qn("fo", "font-weight"), "")
    if foreground is None or background is None:
        return UnmeasuredContrast(
            location, "The foreground or text background is not a solid sRGB colour."
        )
    if not points or weight not in {"normal", "bold"}:
        return UnmeasuredContrast(location, "The font size or weight is unestablished.")
    if any(
        key.rsplit("}", 1)[-1] in {"opacity", "use-window-font-color", "text-outline"}
        for key in props
    ):
        return UnmeasuredContrast(location, "The effective style changes colour or compositing.")
    return measure(location, foreground, background, float(points[1]), bold=weight == "bold")


def audit_contrast(document: OdfDocument, report: Report) -> None:
    rows: list[Contrast] = []
    for index, block in enumerate(text_nodes(document.tree(Part.CONTENT), *BLOCKS), 1):
        if not visible_words(block):
            continue
        location = f"visible text block {index}"
        if len(block) or not visible_words(block).isascii():
            rows.append(
                UnmeasuredContrast(location, "Mixed inline runs require separate measurement.")
            )
            continue
        try:
            rows.append(_measure_style(location, effective_text_properties(document, block)))
        except DocumentRefusal:
            rows.append(UnmeasuredContrast(location, "Inherited text properties are unresolved."))
    if rows:
        observations = ContrastMeasurements(tuple(rows))
        report.measure(observations)
        if observations.below:
            report.raise_(rules.CONTRAST001, details={"count": observations.below})
