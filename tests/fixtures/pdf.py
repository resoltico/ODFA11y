# SPDX-License-Identifier: AGPL-3.0-only
"""Build small synthetic PDFs: tagged structure trees, and text pages with links."""

from typing import Any, cast
lazy from collections.abc import Sequence
lazy from pathlib import Path

from lxml import etree
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    StreamObject,
    TextStringObject,
)
lazy from pypdf import PageObject
lazy from pypdf.generic import IndirectObject, PdfObject

Spec = str | tuple[str, "Sequence[Spec]"]


def _font() -> DictionaryObject:
    return DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })


def _write_text(writer: PdfWriter, page: PageObject, lines: Sequence[str], y: float) -> None:
    operations = [
        f"BT /F1 12 Tf 10 {y - 16 * index} Td ({line}) Tj ET" for index, line in enumerate(lines)
    ]
    set_page_content(writer, page, "\n".join(operations))


def set_page_content(writer: PdfWriter, page: PageObject, operators: str) -> None:
    """Replace a page's content stream; the page gets the font ``/F1`` and a property list ``/MC0``.

    ``/MC0`` is a ``/Properties`` entry with MCID 0, for ``/P /MC0 BDC``.
    """
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): _font()}),
        NameObject("/Properties"): DictionaryObject({
            NameObject("/MC0"): DictionaryObject({NameObject("/MCID"): NumberObject(0)})
        }),
    })
    content = DecodedStreamObject()
    content.set_data(operators.encode())
    page[NameObject("/Contents")] = writer._add_object(content)


def marked_text(mcid: int, text: str = "Synthetic text") -> str:
    """Show ``text`` inside a marked-content sequence.

    Returns
    -------
    str
        Content-stream operators for a sequence carrying ``mcid``.

    """
    return f"/P <</MCID {mcid}>> BDC BT /F1 12 Tf 10 50 Td ({text}) Tj ET EMC"


def _add_element(
    writer: PdfWriter, spec: Spec, parent: IndirectObject, role_alt: str | None, mcids: list[int]
) -> IndirectObject:
    tag, children = (spec, ()) if isinstance(spec, str) else spec
    element = DictionaryObject({
        NameObject("/Type"): NameObject("/StructElem"),
        NameObject("/S"): NameObject(f"/{tag}"),
        NameObject("/P"): parent,
        NameObject("/Pg"): writer.pages[0].indirect_reference,
    })
    reference = writer._add_object(element)
    if children:
        element[NameObject("/K")] = ArrayObject([
            _add_element(writer, child, reference, role_alt, mcids) for child in children
        ])
    else:
        element[NameObject("/K")] = NumberObject(len(mcids))
        mcids.append(len(mcids))
    if role_alt is not None and tag in {"Figure", "Illustration"}:
        element[NameObject("/Alt")] = TextStringObject(role_alt)
    return reference


def tagged_writer(
    structure: Sequence[Spec] = ("H1",),
    *,
    role_map: dict[str, str] | None = None,
    figure_alt: str | None = None,
    link_annotations: int = 0,
) -> PdfWriter:
    """Create a one-page PDF with every marker the audit looks for and a given structure tree.

    Each leaf element refers to its own MCID (0, 1, ... in tree order) and the page shows text
    in a marked-content sequence for each; without leaves the text is an artifact.

    Returns
    -------
    PdfWriter
        A writer; each ``structure`` entry is a tag or ``(tag, children)``.

    """
    writer = PdfWriter()
    page = writer.add_blank_page(width=100, height=100)
    writer.add_metadata({"/Title": "Synthetic PDF"})
    root = writer.root_object
    root[NameObject("/Lang")] = TextStringObject("en-GB")
    root[NameObject("/MarkInfo")] = DictionaryObject({
        NameObject("/Marked"): BooleanObject(value=True)
    })
    writer.create_viewer_preferences()[NameObject("/DisplayDocTitle")] = BooleanObject(value=True)
    metadata = DecodedStreamObject()
    metadata.set_data(
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:ua="http://www.aiim.org/pdfua/ns/id/">'
        b"<ua:part>1</ua:part></x:xmpmeta>"
    )
    metadata[NameObject("/Type")] = NameObject("/Metadata")
    metadata[NameObject("/Subtype")] = NameObject("/XML")
    root[NameObject("/Metadata")] = writer._add_object(metadata)
    tree = DictionaryObject({NameObject("/Type"): NameObject("/StructTreeRoot")})
    reference = writer._add_object(tree)
    mcids: list[int] = []
    tree[NameObject("/K")] = ArrayObject([
        _add_element(writer, spec, reference, figure_alt, mcids) for spec in structure
    ])
    if role_map:
        tree[NameObject("/RoleMap")] = DictionaryObject({
            NameObject(f"/{key}"): NameObject(f"/{value}") for key, value in role_map.items()
        })
    root[NameObject("/StructTreeRoot")] = reference
    set_page_content(
        writer,
        page,
        "\n".join(marked_text(mcid) for mcid in mcids)
        or "/Artifact BMC BT /F1 12 Tf 10 50 Td (Synthetic text) Tj ET EMC",
    )
    if link_annotations:
        page[NameObject("/Annots")] = ArrayObject([
            writer._add_object(_link_annotation("https://example.test/a", 10, 40))
            for _ in range(link_annotations)
        ])
    return writer


def link_elements(writer: PdfWriter) -> list[IndirectObject]:
    """List the Link structure elements of a synthetic PDF in tree order.

    Returns
    -------
    list[IndirectObject]
        References to every structure element tagged ``Link``.

    """
    found: list[IndirectObject] = []
    pending: list[Any] = [writer.root_object["/StructTreeRoot"]]
    while pending:
        reference = pending.pop()
        element = reference.get_object()
        if element.get("/S") == "/Link":
            found.append(reference)
        kids = element.get("/K")
        if isinstance(kids, ArrayObject):
            pending.extend(reversed([kid for kid in kids if hasattr(kid, "get_object")]))
    return found


def map_link(
    writer: PdfWriter,
    element: IndirectObject,
    annotation: IndirectObject,
    *,
    page: IndirectObject | None = None,
) -> None:
    """Add an ``/OBJR`` kid to a structure element that refers to an annotation.

    ``page`` defaults to the first page; pass another page to declare a wrong one.
    """
    owner = page if page is not None else writer.pages[0].indirect_reference
    assert owner is not None
    reference = DictionaryObject({
        NameObject("/Type"): NameObject("/OBJR"),
        NameObject("/Obj"): annotation,
        NameObject("/Pg"): owner,
    })
    target = cast("DictionaryObject", element.get_object())
    kids = target.get("/K")
    items = list(kids) if isinstance(kids, ArrayObject) else []
    target[NameObject("/K")] = ArrayObject([*items, reference])


def dictionary(reference: IndirectObject) -> DictionaryObject:
    """Resolve a reference to the dictionary it names.

    Returns
    -------
    DictionaryObject
        The referenced dictionary, for direct editing.

    """
    return cast("DictionaryObject", reference.get_object())


def annotation_references(writer: PdfWriter) -> list[IndirectObject]:
    """List the first page's annotations.

    Returns
    -------
    list[IndirectObject]
        References to the page's annotation dictionaries.

    """
    annotations = writer.pages[0]["/Annots"]
    assert isinstance(annotations, ArrayObject)
    return list(annotations)


def _link_annotation(uri: str, x: float, y: float) -> DictionaryObject:
    return DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/Link"),
        NameObject("/Rect"): ArrayObject([FloatObject(v) for v in (x, y, x + 40, y + 10)]),
        NameObject("/Contents"): TextStringObject(uri),
        NameObject("/A"): DictionaryObject({
            NameObject("/S"): NameObject("/URI"),
            NameObject("/URI"): TextStringObject(uri),
        }),
    })


def text_pdf(
    path: Path,
    pages: Sequence[Sequence[str]],
    *,
    size: tuple[float, float] = (200, 200),
    top: float = 180,
    links: Sequence[str] = (),
) -> Path:
    """Write a PDF whose pages hold the given lines of text; ``links`` land on page one.

    Returns
    -------
    Path
        The written file.

    """
    writer = PdfWriter()
    for index, lines in enumerate(pages):
        page = writer.add_blank_page(width=size[0], height=size[1])
        _write_text(writer, page, lines, top)
        if index == 0 and links:
            annotations: list[Any] = [
                writer._add_object(_link_annotation(uri, 10, 20 + 15 * n))
                for n, uri in enumerate(links)
            ]
            page[NameObject("/Annots")] = ArrayObject(annotations)
    writer.write(path)
    return path


def register(writer: PdfWriter, value: PdfObject) -> IndirectObject:
    """Register an indirect fixture object using pypdf's only registration API.

    Returns
    -------
    IndirectObject
        The registered reference.

    """
    return writer._add_object(value)


def declare_wtpdf_specimen(source: Path, destination: Path) -> None:
    """Author a separate validator specimen from a synthetic, tested PDF/UA-2 input."""
    document = PdfWriter(str(source), incremental=True)
    metadata = document.root_object["/Metadata"]
    assert isinstance(metadata, StreamObject)
    xmp = etree.fromstring(metadata.get_data())
    rdf = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    namespace = "http://pdfa.org/declarations/"
    description = xmp.find(f".//{{{rdf}}}Description")
    assert description is not None
    declarations = etree.SubElement(description, f"{{{namespace}}}declarations")
    bag = etree.SubElement(declarations, f"{{{rdf}}}Bag")
    for level in ("accessibility", "reuse"):
        node = etree.SubElement(bag, f"{{{rdf}}}li", {f"{{{rdf}}}parseType": "Resource"})
        etree.SubElement(
            node, f"{{{namespace}}}conformsTo"
        ).text = f"http://pdfa.org/declarations/wtpdf#{level}1.0"
    stream = DecodedStreamObject()
    stream.set_data(etree.tostring(xmp))
    stream[NameObject("/Type")] = NameObject("/Metadata")
    stream[NameObject("/Subtype")] = NameObject("/XML")
    document.root_object[NameObject("/Metadata")] = document._add_object(stream)
    document.write(destination)


def namespace_writer(*, resolves: bool = True) -> PdfWriter:
    """Author a PDF 2.0 namespace link to a standard paragraph role."""
    writer = tagged_writer(("ReviewParagraph",))
    writer.pdf_header = "%PDF-2.0"
    tree = cast(DictionaryObject, writer.root_object["/StructTreeRoot"])
    standard = writer._add_object(
        DictionaryObject({
            NameObject("/Type"): NameObject("/Namespace"),
            NameObject("/NS"): TextStringObject("http://iso.org/pdf2/ssn"),
        })
    )
    custom = writer._add_object(
        DictionaryObject({
            NameObject("/Type"): NameObject("/Namespace"),
            NameObject("/NS"): TextStringObject("https://example.invalid/review"),
            NameObject("/RoleMapNS"): DictionaryObject({
                NameObject("/ReviewParagraph"): ArrayObject([
                    NameObject("/P" if resolves else "/Unknown"),
                    standard,
                ]),
            }),
        })
    )
    tree[NameObject("/Namespaces")] = ArrayObject([standard, custom])
    child = cast(DictionaryObject, cast(ArrayObject, tree["/K"])[0].get_object())
    child[NameObject("/NS")] = custom
    metadata = cast(StreamObject, writer.root_object["/Metadata"])
    metadata.set_data(
        b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
        b'xmlns:ua="http://www.aiim.org/pdfua/ns/id/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        b"<rdf:Description><ua:part>2</ua:part><dc:title><rdf:Alt>"
        b'<rdf:li xml:lang="x-default">Review namespace test</rdf:li>'
        b"</rdf:Alt></dc:title></rdf:Description></rdf:RDF>"
    )
    return writer
