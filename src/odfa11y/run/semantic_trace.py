# SPDX-License-Identifier: AGPL-3.0-only
"""Trace only relationships with unique independent evidence at every boundary."""

import base64
import binascii
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from io import BytesIO
from typing import Literal
from urllib.parse import urlsplit

from PIL import Image

from odfa11y.concepts import visible_words
from odfa11y.concepts.graphic_identity import GraphicIdentity
from odfa11y.concepts.links import document_links, link_location
from odfa11y.errors import OdfA11yError
from odfa11y.families.text import table_targets
from odfa11y.odf import NS, Family, OdfDocument, Part, qn, select_elements
from odfa11y.odf.resources import local_resource_path
from odfa11y.pdf.observed_semantics import (
    MAX_IMAGE_PIXELS,
    MAX_SIMPLE_TABLE_AXIS,
    PdfSemantic,
    PdfSemantics,
    PdfTable,
    rgb_identity,
)
from odfa11y.run.record import Trace, TraceDecision
from odfa11y.run.state import RunState

MAX_TRACE_IMAGE_BYTES = 2 * 1024 * 1024
MAX_TRACE_ITEMS = 512
PNG_IHDR_MIN = 24


@dataclass(frozen=True, slots=True)
class _SourceObject:
    location: str
    identity: str | None
    values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _SourceTable:
    location: str
    cells: tuple[tuple[str, ...], ...]
    column_headers: tuple[bool, ...]


@dataclass(frozen=True, slots=True)
class SourceSemantics:
    figures: tuple[_SourceObject, ...] = ()
    links: tuple[_SourceObject, ...] = ()
    tables: tuple[_SourceTable, ...] = ()


def observe_source(document: OdfDocument) -> SourceSemantics:
    if document.kind is None or document.kind.family is not Family.TEXT:
        return SourceSemantics()
    try:
        return SourceSemantics(
            tuple(_figures(document)), tuple(_links(document)), _tables(document)
        )
    except OSError, ValueError, OdfA11yError:
        return SourceSemantics()


def observe_trace(state: RunState, pdf: PdfSemantics | None) -> tuple[Trace, ...]:
    if state.family.family is not Family.TEXT or state.candidate is None:
        return ()
    if pdf is None:
        return (Trace("figure", "content", "unmeasured", "PDF structure was not inspectable."),)
    try:
        original = state.source_semantics or SourceSemantics()
        candidate = state.candidate.document
        observed = (
            *_associate("figure", original.figures, _figures(candidate), pdf.figures),
            *_associate("link", original.links, _links(candidate), pdf.links),
            *_trace_tables(original.tables, _tables(candidate), pdf.tables),
        )
        return _bind_decisions(state, observed)
    except OSError, ValueError, OdfA11yError:
        return (Trace("figure", "content", "unmeasured", "A trace input could not be inspected."),)


def _bind_decisions(state: RunState, observed: tuple[Trace, ...]) -> tuple[Trace, ...]:
    targeted = defaultdict(list)
    for decision in state.decisions:
        if decision.target is not None:
            target = decision.target
            targeted[target.path].append(
                TraceDecision(decision.kind.id, target.path, target.fingerprint)
            )
    linked = [
        replace(row, reviewed=tuple(targeted.get(row.source_location, ())))
        if row.source_location is not None
        else row
        for row in observed
    ]
    matched = {item for row in linked for item in row.reviewed}
    capability_kinds: dict[str, Literal["figure", "link", "table"]] = {
        "graphic.alternative": "figure",
        "graphic.role": "figure",
        "link.description": "link",
        "table.headers": "table",
    }
    linked.extend(
        Trace(
            capability_kinds[item.kind_id],
            item.target,
            "unmeasured",
            "The reviewed target has no independently identified PDF observation.",
            source_location=item.target,
            reviewed=(item,),
        )
        for decisions in targeted.values()
        for item in decisions
        if item.kind_id in capability_kinds and item not in matched
    )
    return tuple(linked)


def _associate(
    kind: Literal["figure", "link"],
    source: tuple[_SourceObject, ...],
    candidate: list[_SourceObject],
    pdf: tuple[PdfSemantic, ...],
) -> list[Trace]:
    if any(len(values) > MAX_TRACE_ITEMS for values in (source, candidate, pdf)):
        return [
            Trace(
                kind, "document", "unmeasured", "The semantic trace observation limit was exceeded."
            )
        ]
    originals = defaultdict(list)
    modifications = defaultdict(list)
    exported = defaultdict(list)
    for row in source:
        originals[row.identity].append(row)
    for row in candidate:
        modifications[row.identity].append(row)
    for row in pdf:
        exported[row.identity].append(row)
    results = []
    for row in candidate:
        key = row.identity
        if key is None:
            results.append(
                Trace(kind, row.location, "unmeasured", "No supported independent matching key.")
            )
        elif len(originals[key]) != 1 or len(modifications[key]) != 1 or len(exported[key]) > 1:
            results.append(
                Trace(
                    kind,
                    row.location,
                    "ambiguous",
                    "The matching key is not unique across artifacts.",
                )
            )
        elif not exported[key]:
            original = originals[key][0]
            results.append(
                Trace(
                    kind,
                    row.location,
                    "missing",
                    "No independently matched PDF observation.",
                    source_location=original.location,
                    source_values=original.values,
                    candidate_values=row.values,
                )
            )
        else:
            actual = exported[key][0]
            comparable = bool(row.values) and (
                len(row.values) == 1 or row.values == actual.alternatives
            )
            state: Literal["matched", "mismatch", "unmeasured"] = "unmeasured"
            detail = "This combination of alternate fields needs explicit reader review."
            if comparable:
                state = "matched" if row.values == actual.alternatives else "mismatch"
                detail = (
                    "The candidate descriptions survived."
                    if state == "matched"
                    else "The exported alternatives differ from the candidate."
                )
            results.append(
                Trace(
                    kind,
                    row.location,
                    state,
                    detail,
                    actual.page,
                    source_location=originals[key][0].location,
                    source_values=originals[key][0].values,
                    candidate_values=row.values,
                    observed_values=actual.alternatives,
                    pdf_objects=actual.objects,
                )
            )
    return results


def _links(document: OdfDocument) -> list[_SourceObject]:
    result = []
    for index, link in enumerate(document_links(document), 1):
        uri = link.get(qn("xlink", "href"), "")
        try:
            key = uri if urlsplit(uri).scheme in {"https", "http", "mailto"} else None
        except ValueError:
            key = None
        title = link.get(qn("office", "title"), "").strip()
        result.append(
            _SourceObject(link_location(link, index).path, key, (title,) if title else ())
        )
    return result


def _figures(document: OdfDocument) -> list[_SourceObject]:
    result = []
    frames = select_elements(document.tree(Part.CONTENT), "//office:text//draw:frame")
    if len(frames) > MAX_TRACE_ITEMS:
        message = "Too many figures for bounded semantic trace."
        raise OdfA11yError(message)
    identity = GraphicIdentity(document, frames)
    for frame in frames:
        image = frame.find("draw:image", NS)
        pixels = _odf_pixels(document, image) if image is not None else None
        title = frame.findtext("svg:title", default="", namespaces=NS).strip()
        description = frame.findtext("svg:desc", default="", namespaces=NS).strip()
        result.append(
            _SourceObject(
                identity.target(frame),
                pixels,
                tuple(dict.fromkeys(value for value in (title, description) if value)),
            )
        )
    return result


def _odf_pixels(document: OdfDocument, image) -> str | None:
    member = local_resource_path(image.get(qn("xlink", "href"), ""))
    inline = image.findtext("office:binary-data", namespaces=NS)
    try:
        if inline and len(inline) <= MAX_TRACE_IMAGE_BYTES:
            payload = base64.b64decode("".join(inline.split()), validate=True)
        elif member:
            payload = document.storage.read(member)
        else:
            return None
        if len(payload) > MAX_TRACE_IMAGE_BYTES or not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        if len(payload) < PNG_IHDR_MIN or payload[12:16] != b"IHDR":
            return None
        width = int.from_bytes(payload[16:20])
        height = int.from_bytes(payload[20:24])
        if not 0 < width * height <= MAX_IMAGE_PIXELS:
            return None
        with Image.open(BytesIO(payload), formats=("PNG",)) as pixels:
            if pixels.width * pixels.height > MAX_IMAGE_PIXELS or pixels.mode != "RGB":
                return None
            return rgb_identity(pixels.width, pixels.height, pixels.tobytes())
    except OSError, ValueError, KeyError, binascii.Error, OdfA11yError:
        return None


def _tables(document: OdfDocument) -> tuple[_SourceTable, ...]:
    results = []
    for target, table in table_targets(document):
        path = target
        rows = select_elements(
            table, "./table:table-row | ./table:table-header-rows/table:table-row"
        )
        values = _table_values(rows)
        results.append(_SourceTable(path, *values))
    return tuple(results)


def _table_values(rows) -> tuple[tuple[tuple[str, ...], ...], tuple[bool, ...]]:
    if not rows or len(rows) > MAX_SIMPLE_TABLE_AXIS:
        return (), ()
    cells = []
    headers = []
    for row in rows:
        elements = list(row)
        if (
            row.get(qn("table", "number-rows-repeated"), "1") != "1"
            or not elements
            or len(elements) > MAX_SIMPLE_TABLE_AXIS
            or any(not _simple_cell(cell) for cell in elements)
        ):
            return (), ()
        words = tuple(visible_words(cell) for cell in elements)
        if not all(words):
            return (), ()
        cells.append(words)
        headers.extend([row.getparent().tag == qn("table", "table-header-rows")] * len(words))
    return (tuple(cells), tuple(headers)) if len({len(row) for row in cells}) == 1 else ((), ())


def _simple_cell(cell) -> bool:
    return (
        cell.tag == qn("table", "table-cell")
        and all(
            cell.get(qn("table", key), "1") == "1"
            for key in ("number-columns-repeated", "number-columns-spanned", "number-rows-spanned")
        )
        and len(cell) == 1
        and cell[0].tag == qn("text", "p")
        and not len(cell[0])
    )


def _trace_tables(
    source: tuple[_SourceTable, ...],
    candidate: tuple[_SourceTable, ...],
    pdf: tuple[PdfTable, ...],
) -> list[Trace]:
    originals = defaultdict(list)
    for row in source:
        originals[row.cells].append(row)
    changes = Counter(row.cells for row in candidate)
    exports = defaultdict(list)
    for row in pdf:
        exports[row.cells].append(row)
    result = []
    for row in candidate:
        key = row.cells
        if not key:
            result.append(
                Trace(
                    "table", row.location, "unmeasured", "Table is outside the simple grid scope."
                )
            )
        elif len(originals[key]) != 1 or changes[key] != 1 or len(exports[key]) > 1:
            result.append(
                Trace(
                    "table",
                    row.location,
                    "ambiguous",
                    "Cell text does not identify a unique table.",
                )
            )
        elif not exports[key]:
            result.append(
                Trace(
                    "table",
                    row.location,
                    "unmeasured",
                    "Native header trace requires a unique PDF table with cell ActualText.",
                    source_location=originals[key][0].location,
                    source_values=tuple(
                        "column header" if cell else "data"
                        for cell in originals[key][0].column_headers
                    ),
                    candidate_values=tuple(
                        "column header" if cell else "data" for cell in row.column_headers
                    ),
                )
            )
        else:
            actual = exports[key][0]
            match = row.column_headers == actual.column_headers
            result.append(
                Trace(
                    "table",
                    row.location,
                    "matched" if match else "mismatch",
                    "Compared column headers for the matched text grid.",
                    actual.page,
                    source_location=originals[key][0].location,
                    source_values=tuple(
                        "column header" if cell else "data"
                        for cell in originals[key][0].column_headers
                    ),
                    candidate_values=tuple(
                        "column header" if cell else "data" for cell in row.column_headers
                    ),
                    observed_values=tuple(
                        "column header" if cell else "data" for cell in actual.column_headers
                    ),
                    pdf_objects=actual.objects,
                )
            )
    return result
