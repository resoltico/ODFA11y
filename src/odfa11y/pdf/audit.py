# SPDX-License-Identifier: AGPL-3.0-only
"""Inspect parsed PDF objects for accessibility diagnostics."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal

from lxml import etree
from pypdf.errors import PyPdfError
from pypdf.generic import BooleanObject, StreamObject
lazy from pypdf.generic import DictionaryObject

from odfa11y.contracts import Description
from odfa11y.errors import ToolFailure
from odfa11y.odf import names as xml_names
from odfa11y.pdf.contrast import observe_contrast
from odfa11y.pdf.observed_semantics import PdfSemantics, observe_semantics
from odfa11y.pdf.reading import BoundedPdf, open_pdf
from odfa11y.pdf.reading.objects import dictionary, resolve
from odfa11y.pdf.structure.checks import StructureAnalysis, audit_structure
from odfa11y.pdf.structure.fonts import Font, read_fonts
from odfa11y.pdf.structure.links import link_annotations
from odfa11y.pdf.validation import PdfTarget
from odfa11y.report import Report
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from odfa11y.safe_xml import parse_secure

PDFUA_PART = xml_names.PDFUA_PART
UA2_PART = 2
_PDF_VERSION = re.compile(r"(?:1\.[0-7]|2\.0)")
_WTPDF = "http://pdfa.org/declarations/wtpdf#"


@dataclass(frozen=True, slots=True)
class PdfMeasurements:
    """Measurements produced by pdf-document analysis; None denotes unmeasured data."""

    producer: Literal["pdf-document"] = field(default="pdf-document", init=False)
    page_count: Annotated[int | None, Description("Pages in the inspected PDF.")] = None
    format: Annotated[str | None, Description("PDF header format declaration.")] = None
    text_character_count: Annotated[int | None, Description("Extractable text characters.")] = None
    described_graphic_count: Annotated[
        int | None, Description("Inspected graphical content with descriptions.")
    ] = None
    title: Annotated[str | None, Description("PDF document title.")] = None
    language: Annotated[str | None, Description("PDF catalog language.")] = None
    ua_part: Annotated[int | None, Description("Declared PDF/UA part.")] = None
    effective_format: Annotated[str | None, Description("Effective PDF version.")] = None
    xmp_title: Annotated[str | None, Description("Default document title in XMP.")] = None
    wtpdf_claims: Annotated[
        tuple[str, ...] | None, Description("Exact recognized Well-Tagged PDF declarations.")
    ] = None


@dataclass(frozen=True, slots=True)
class PdfInspection:
    report: Report
    structure: StructureAnalysis | None
    fonts: tuple[Font, ...] | None = None
    link_descriptions: tuple[str, ...] = ()
    image_operations: int = 0
    artifact_image_operations: int = 0
    semantics: PdfSemantics | None = None


def inspect_pdf(
    pdf_path: str | Path,
    *,
    target: PdfTarget = PdfTarget.UA1,
    trace: bool = False,
    checkpoint: Callable[[], None] | None = None,
) -> PdfInspection:
    """Inspect PDF accessibility markers without claiming full conformance.

    Returns
    -------
    Report
        Structural accessibility findings and PDF metadata.

    """
    pdf_path = Path(pdf_path)
    report = Report(kind=ReportKind.PDF, subject=str(pdf_path), _sources=(pdf_path,))
    try:
        return _inspect(pdf_path, report, target, trace=trace, checkpoint=checkpoint)
    except (OSError, PyPdfError, ValueError, KeyError, RecursionError, ToolFailure) as exc:
        report.raise_(rules.PDF001, f"Cannot inspect PDF: {exc}")
    return PdfInspection(report, None)


def audit_pdfua(pdf_path: str | Path) -> Report:
    return inspect_pdf(pdf_path).report


def _inspect(
    pdf_path: Path,
    report: Report,
    target: PdfTarget,
    *,
    trace: bool,
    checkpoint: Callable[[], None] | None,
) -> PdfInspection:
    if checkpoint is not None:
        checkpoint()
    with open_pdf(pdf_path) as pdf:
        _audit_metadata(pdf, report, target)
        annotations = link_annotations(pdf)
        if checkpoint is not None:
            checkpoint()
        analysis = audit_structure(pdf.structure, report, annotations, pdf.contents, target=target)
        _audit_content(pdf, report, analysis.described_graphics, checkpoint)
        if checkpoint is not None:
            checkpoint()
        contrast = observe_contrast(pdf)
        report.measure(contrast)
        if contrast.below:
            report.raise_(rules.CONTRAST001, details={"count": contrast.below})
        descriptions = [item.description for item in annotations if item.description is not None]
        descriptions += [
            value
            for node in pdf.structure.walk()
            if node.role == "Link" and isinstance((value := node.element.get("/Alt")), str)
        ]
        scans = [scan for page in pdf.contents for _, scan in page.scopes]
        return PdfInspection(
            report,
            analysis,
            read_fonts(pdf),
            tuple(descriptions),
            sum(scan.image_operations for scan in scans),
            sum(scan.artifact_image_operations for scan in scans),
            observe_semantics(pdf) if trace else None,
        )


def _audit_metadata(reader: BoundedPdf, report: Report, target: PdfTarget) -> DictionaryObject:
    report.measure(PdfMeasurements(page_count=len(reader.pages)))
    identity = _identity(reader)
    report.measure(identity)
    title = (reader.metadata.title or "").strip() if reader.metadata else ""
    if target in {PdfTarget.UA2, PdfTarget.WTPDF_ACCESSIBILITY}:
        title = identity.xmp_title or ""
    if title:
        report.measure(PdfMeasurements(title=title))
    elif target is not PdfTarget.WTPDF_REUSE:
        report.raise_(rules.PDF002, "PDF document title metadata is missing.")
    catalog = reader.catalog
    language = catalog.get("/Lang")
    if isinstance(language, str) and language.strip():
        report.measure(PdfMeasurements(language=language))
    elif target is not PdfTarget.WTPDF_REUSE:
        report.raise_(rules.PDF003, "PDF catalog /Lang is missing.")
    marked = dictionary(catalog.get("/MarkInfo")).get("/Marked")
    if not isinstance(marked, BooleanObject) or not marked.value:
        report.raise_(rules.PDF004, "PDF is not marked as a tagged document.")
    structure = dictionary(catalog.get("/StructTreeRoot"))
    if not structure:
        report.raise_(rules.PDF005, "PDF has no /StructTreeRoot.")
    display_title = dictionary(catalog.get("/ViewerPreferences")).get("/DisplayDocTitle")
    if target is not PdfTarget.WTPDF_REUSE and (
        not isinstance(display_title, BooleanObject) or not display_title.value
    ):
        report.raise_(rules.PDF006, "PDF viewer preferences do not display the title.")
    _check_declaration(report, identity, target)
    return structure


def _check_declaration(report: Report, identity: PdfMeasurements, target: PdfTarget) -> None:
    if target is PdfTarget.UA1 and identity.ua_part != 1:
        report.raise_(rules.PDF007, "PDF XMP metadata does not declare PDF/UA-1.")
    if target is PdfTarget.UA2 and (
        identity.ua_part != UA2_PART or identity.effective_format != "PDF-2.0"
    ):
        report.raise_(rules.PDF028, "PDF/UA-2 requires PDF 2.0 and a part 2 XMP declaration.")
    if target in {PdfTarget.WTPDF_ACCESSIBILITY, PdfTarget.WTPDF_REUSE}:
        claim = "accessibility1.0" if target is PdfTarget.WTPDF_ACCESSIBILITY else "reuse1.0"
        if identity.effective_format != "PDF-2.0" or claim not in (identity.wtpdf_claims or ()):
            report.raise_(rules.PDF028, f"The requested WTPDF level requires PDF 2.0 and {claim}.")


def observe_pdf_identity(pdf_path: Path, report: Report) -> None:
    """Record the PDF and XMP declarations separately from validator conclusions."""
    try:
        with open_pdf(pdf_path) as reader:
            report.measure(_identity(reader))
    except OSError, PyPdfError, ValueError, KeyError, RecursionError, ToolFailure:
        report.measure(PdfMeasurements())


def _identity(reader: BoundedPdf) -> PdfMeasurements:
    header = reader.header.removeprefix("%")
    header_version = header.removeprefix("PDF-")
    declared = str(reader.catalog.get("/Version", "")).removeprefix("/")
    effective = (
        "PDF-" + max(header_version, declared)
        if _PDF_VERSION.fullmatch(header_version)
        and (not declared or _PDF_VERSION.fullmatch(declared))
        else None
    )
    metadata = resolve(reader.catalog.get("/Metadata"))
    if not isinstance(metadata, StreamObject):
        return PdfMeasurements(format=header, effective_format=effective)
    try:
        root = parse_secure(reader.data(metadata))
    except etree.XMLSyntaxError:
        return PdfMeasurements(format=header, effective_format=effective)
    parts = _xmp_values(root, PDFUA_PART)
    claims = _xmp_values(root, xml_names.PDF_DECLARATION)
    title = next(
        (
            node.text.strip()
            for title in root.iter(xml_names.DC_TITLE)
            for node in title.iter(xml_names.RDF_ITEM)
            if node.get(xml_names.XML_LANG) == "x-default" and node.text and node.text.strip()
        ),
        None,
    )
    return PdfMeasurements(
        format=header,
        effective_format=effective,
        ua_part=1 if parts == {"1"} else 2 if parts == {"2"} else None,
        xmp_title=title,
        wtpdf_claims=tuple(
            name for name in ("accessibility1.0", "reuse1.0") if _WTPDF + name in claims
        ),
    )


def _xmp_values(root: etree._Element, name: str) -> set[str]:
    return {
        value.strip()
        for node in root.iter()
        if (value := node.text if node.tag == name else node.get(name)) is not None
    }


def _audit_content(
    reader: BoundedPdf, report: Report, graphics: int, checkpoint: Callable[[], None] | None
) -> None:
    if not reader.pages:
        report.raise_(rules.PDF010, "PDF contains no pages.")
        return
    text_chars = 0
    for index in range(len(reader.pages)):
        if checkpoint is not None:
            checkpoint()
        text_chars += len(reader.text(index))
    report.measure(PdfMeasurements(text_character_count=text_chars))
    report.measure(PdfMeasurements(described_graphic_count=graphics))
    if not text_chars and not graphics:
        report.raise_(
            rules.PDF011, "No extractable text or inspected described graphical content was found."
        )
