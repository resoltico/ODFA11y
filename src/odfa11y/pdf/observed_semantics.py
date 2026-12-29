# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded structure observations with independent image and link keys."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256

from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject, StreamObject

from odfa11y.pdf.reading import BoundedPdf
from odfa11y.pdf.reading.objects import dictionary, resolve, xref
from odfa11y.pdf.reading.structure import StructureNode
from odfa11y.pdf.reading.uri import effective_uri, uri_base
from odfa11y.pdf.structure.links import annotation_objects

RGB_BITS = 8
MAX_SIMPLE_TABLE_AXIS = 16
MAX_IMAGE_PIXELS = 262_144


@dataclass(frozen=True, slots=True)
class PdfSemantic:
    identity: str
    alternatives: tuple[str, ...]
    page: int
    objects: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class PdfSemantics:
    figures: tuple[PdfSemantic, ...]
    links: tuple[PdfSemantic, ...]
    tables: tuple[PdfTable, ...]


def observe_semantics(pdf: BoundedPdf) -> PdfSemantics:
    return PdfSemantics(figures(pdf), links(pdf), tables(pdf))


def rgb_identity(width: int, height: int, pixels: bytes) -> str:
    return sha256(f"{width}x{height}:".encode() + pixels).hexdigest()


def figures(pdf: BoundedPdf) -> tuple[PdfSemantic, ...]:
    pages = {
        xref(page.page.indirect_reference): (index, page)
        for index, page in enumerate(pdf.contents, 1)
    }
    nodes = {
        (page, stream): scan
        for page, (_index, content) in pages.items()
        for stream, scan in content.scopes
    }
    identities = {}
    observations = []
    for node in pdf.structure.walk():
        if node.role != "Figure" or node.children or len(node.marked_content) != 1:
            continue
        reference = node.marked_content[0]
        if reference.stream_xref is not None or reference.page_xref not in pages:
            continue
        scan = nodes.get(reference.identity)
        names = scan.image_mcids.get(reference.mcid, ()) if scan else ()
        if len(names) != 1:
            continue
        index, page = pages[reference.page_xref]
        resource = dictionary(dictionary(page.page.get("/Resources")).get("/XObject"))
        image = resolve(resource.get(names[0]))
        if not isinstance(image, StreamObject):
            continue
        if id(image) not in identities:
            identities[id(image)] = _pixel_identity(pdf, image)
        identity = identities[id(image)]
        if identity:
            alt = node.element.get("/Alt")
            observations.append(
                PdfSemantic(
                    identity,
                    (str(alt),) if isinstance(alt, str) else (),
                    index,
                    _object_numbers(node.element, image),
                )
            )
    return tuple(observations)


def _pixel_identity(pdf: BoundedPdf, image: StreamObject) -> str | None:
    width, height = image.get("/Width"), image.get("/Height")
    if (
        not isinstance(width, int)
        or not isinstance(height, int)
        or not 0 < width * height <= MAX_IMAGE_PIXELS
        or image.get("/ColorSpace") != "/DeviceRGB"
        or image.get("/BitsPerComponent") != RGB_BITS
        or any(key in image for key in ("/SMask", "/Mask", "/Decode"))
    ):
        return None
    data = pdf.data(image)
    return rgb_identity(width, height, data) if len(data) == width * height * 3 else None


def _object_numbers(*objects: object) -> tuple[int, ...]:
    return tuple(sorted({number for item in objects if (number := xref(item)) is not None}))


def links(pdf: BoundedPdf) -> tuple[PdfSemantic, ...]:
    tagged: dict[int, list[str]] = defaultdict(list)
    owners: dict[int, set[int]] = defaultdict(set)
    for node in pdf.structure.walk():
        if node.role == "Link":
            for reference in node.object_references:
                if reference.object_xref is not None:
                    if (number := xref(node.element)) is not None:
                        owners[reference.object_xref].add(number)
                    tagged[reference.object_xref].extend(
                        [str(value)] if isinstance(value := node.element.get("/Alt"), str) else []
                    )
    observations = []
    try:
        base = uri_base(pdf.catalog)
        for index, page in enumerate(pdf.pages, 1):
            for reference, annotation in annotation_objects(page):
                ref = xref(reference)
                action = dictionary(annotation.get("/A"))
                if ref is None or ref not in tagged or action.get("/S") != "/URI":
                    continue
                uri = effective_uri(action.get("/URI"), base)
                contents = annotation.get("/Contents")
                alts = (*tagged[ref], *((str(contents),) if isinstance(contents, str) else ()))
                observations.append(
                    PdfSemantic(
                        uri, tuple(dict.fromkeys(alts)), index, tuple(sorted({ref, *owners[ref]}))
                    )
                )
    except PdfReadError:
        return ()
    return tuple(observations)


@dataclass(frozen=True, slots=True)
class PdfTable:
    """A simple rectangular table identified by explicit cell ActualText."""

    cells: tuple[tuple[str, ...], ...]
    column_headers: tuple[bool, ...]
    page: int
    objects: tuple[int, ...] = ()


def tables(pdf: BoundedPdf) -> tuple[PdfTable, ...]:
    pages = {xref(page.indirect_reference): index for index, page in enumerate(pdf.pages, 1)}
    observations = []
    for table in pdf.structure.walk():
        if table.role != "Table" or table.page_xref not in pages:
            continue
        rows = [
            row
            for child in table.children
            for row in (child.children if child.role in {"THead", "TBody", "TFoot"} else (child,))
        ]
        if not rows or len(rows) > MAX_SIMPLE_TABLE_AXIS or any(row.role != "TR" for row in rows):
            continue
        fields = [_table_row(row) for row in rows]
        if all(fields) and len({len(row) for row in fields}) == 1:
            observations.append(
                PdfTable(
                    tuple(tuple(value for value, _header in row) for row in fields),
                    tuple(header for row in fields for _value, header in row),
                    pages[table.page_xref],
                    _object_numbers(table.element),
                )
            )
    return tuple(observations)


def _table_row(row: StructureNode) -> tuple[tuple[str, bool], ...]:
    if len(row.children) > MAX_SIMPLE_TABLE_AXIS:
        return ()
    result = []
    for cell in row.children:
        attributes = _table_attributes(cell)
        if attributes is None:
            return ()
        value = cell.element.get("/ActualText")
        if (
            cell.role not in {"TH", "TD"}
            or not isinstance(value, str)
            or not value.strip()
            or attributes.get("/RowSpan", 1) != 1
            or attributes.get("/ColSpan", 1) != 1
        ):
            return ()
        if cell.role == "TH" and attributes.get("/Scope") != "/Column":
            return ()
        result.append((value.strip(), cell.role == "TH"))
    return tuple(result)


def _table_attributes(cell: StructureNode) -> DictionaryObject | None:
    value = resolve(cell.element.get("/A"))
    if value is None:
        return DictionaryObject()
    if isinstance(value, DictionaryObject):
        return value if value.get("/O") == "/Table" else DictionaryObject()
    if not isinstance(value, ArrayObject):
        return None
    tables = [
        item
        for entry in value
        if isinstance((item := resolve(entry)), DictionaryObject) and item.get("/O") == "/Table"
    ]
    if len(tables) > 1:
        return None
    return tables[0] if tables else DictionaryObject()
