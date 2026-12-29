# SPDX-License-Identifier: AGPL-3.0-only
"""Producer-owned observations that may be retained by a run."""

from odfa11y.audit.engine import ExportContextMeasurements
from odfa11y.audit.package import PackageFacts, PackageMeasurements
from odfa11y.concepts.metadata import DocumentMetadata
from odfa11y.contrast import ContrastMeasurements
from odfa11y.families.chart import ChartMeasurements
from odfa11y.families.database import DatabaseMeasurements
from odfa11y.families.formula import FormulaMeasurements
from odfa11y.families.image import ImageMeasurements
from odfa11y.families.pages import PageMeasurements
from odfa11y.families.spreadsheet import SpreadsheetMeasurements
from odfa11y.families.text import (
    LanguageMeasurements,
    ListMeasurements,
    ReadingOrderMeasurements,
    ReferenceMeasurements,
    RevisionMeasurements,
    TableMeasurements,
    TextContentMeasurements,
    TextStyleMeasurements,
    VisibilityMeasurements,
)
from odfa11y.pdf.audit import PdfMeasurements
from odfa11y.pdf.fidelity.compare import FidelityMeasurements
from odfa11y.pdf.structure.checks import PdfNamespaceMeasurements, PdfStructureMeasurements
from odfa11y.pdf.structure.links import PdfLinkMeasurements
from odfa11y.pdf.structure.marked_content import MarkedContentMeasurements
from odfa11y.pdf.validation import ValidationMeasurements

type ArtifactMeasurement = (
    ExportContextMeasurements
    | DocumentMetadata
    | ChartMeasurements
    | DatabaseMeasurements
    | FormulaMeasurements
    | ImageMeasurements
    | PageMeasurements
    | SpreadsheetMeasurements
    | ContrastMeasurements
    | TextStyleMeasurements
    | TextContentMeasurements
    | LanguageMeasurements
    | ListMeasurements
    | ReferenceMeasurements
    | TableMeasurements
    | VisibilityMeasurements
    | ReadingOrderMeasurements
    | RevisionMeasurements
    | PdfMeasurements
    | FidelityMeasurements
    | PdfLinkMeasurements
    | MarkedContentMeasurements
    | PdfStructureMeasurements
    | PdfNamespaceMeasurements
    | ValidationMeasurements
)


type Measurement = ArtifactMeasurement | PackageMeasurements
type SealedMeasurement = ArtifactMeasurement | PackageFacts
