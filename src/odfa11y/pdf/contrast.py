# SPDX-License-Identifier: AGPL-3.0-only
"""Contrast for a bounded PDF page containing solid paint and one literal text run."""

import re

from pypdf.generic import StreamObject

from odfa11y.contrast import ContrastMeasurements, UnmeasuredContrast, measure
from odfa11y.pdf.reading import BoundedPdf
from odfa11y.pdf.reading.objects import dictionary, resolve

_NUMBER = rb"([0-9]{1,6}(?:\.[0-9]{1,8})?)"
_TRIPLE = rb"\s+".join((_NUMBER,) * 3)
_PAIR = rb"\s+".join((_NUMBER,) * 2)
_PAGE = re.compile(
    rb"\s*(?P<paint_tag>/Artifact\s+BMC\s+)?q\s+"
    + _TRIPLE
    + rb"\s+rg\s+0\s+0\s+"
    + _PAIR
    + rb"\s+re\s+f\s+Q(?(paint_tag)\s+EMC)"
    rb"\s+(?P<text_tag>/[A-Za-z0-9]+\s+<<\s*/MCID\s+[0-9]{1,9}\s*>>\s+BDC\s+)?"
    rb"BT\s+" + _TRIPLE + rb"\s+rg\s+(/[A-Za-z0-9]+)\s+" + _NUMBER + rb"\s+Tf"
    rb"\s+" + _PAIR + rb"\s+Td\s+\(([A-Za-z0-9 .,!?-]{1,120})\)\s+Tj\s+ET(?(text_tag)\s+EMC)\s*"
)
MAX_SIMPLE_STREAM = 16_384


def _page_contrast(pdf: BoundedPdf, index: int):
    location = f"PDF page {index + 1}"
    page = pdf.pages[index]
    stream = resolve(page.get("/Contents"))
    resources = dictionary(page.get("/Resources"))
    if (
        not isinstance(stream, StreamObject)
        or any(key in page for key in ("/Group", "/Annots", "/Rotate", "/UserUnit"))
        or any(key in resources for key in ("/ColorSpace", "/ExtGState", "/XObject"))
        or "/OutputIntents" in pdf.catalog
    ):
        return UnmeasuredContrast(
            location, "Page compositing or colour space is outside the measured subset."
        )
    data = pdf.data(stream)
    match = _PAGE.fullmatch(data) if len(data) <= MAX_SIMPLE_STREAM else None
    if match is None:
        return UnmeasuredContrast(
            location, "The stream does not establish a solid page and one text run."
        )
    groups = tuple(
        value
        for index, value in enumerate(match.groups(), 1)
        if index not in match.re.groupindex.values()
    )
    br, bg, bb, width, height, fr, fg, fb = map(float, groups[:8])
    size, x, y = map(float, groups[9:12])
    font = dictionary(dictionary(resources.get("/Font")).get(groups[8].decode("ascii")))
    face = font.get("/BaseFont")
    if (
        str(face) not in {"/Helvetica", "/Helvetica-Bold"}
        or font.get("/Subtype") != "/Type1"
        or "/Encoding" in font
        or max(br, bg, bb, fr, fg, fb) > 1
        or tuple(map(float, page.cropbox)) != (0, 0, width, height)
        or not size > 0
        or x + len(groups[12]) * size >= width
        or not size <= y <= height - size
    ):
        return UnmeasuredContrast(
            location, "Text bounds, typography or the solid background cannot be established."
        )
    return measure(location, (fr, fg, fb), (br, bg, bb), size, bold=face == "/Helvetica-Bold")


def observe_contrast(pdf: BoundedPdf) -> ContrastMeasurements:
    return ContrastMeasurements(
        tuple(_page_contrast(pdf, index) for index in range(len(pdf.pages)))
    )
