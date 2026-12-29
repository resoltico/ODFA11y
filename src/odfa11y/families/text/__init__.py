# SPDX-License-Identifier: AGPL-3.0-only
"""The text family: audit rules, operations and plan tables for text documents."""

from odfa11y.families.text.audit import TextStyleMeasurements
from odfa11y.families.text.domains import table_targets
from odfa11y.families.text.headings.audit import TextContentMeasurements
from odfa11y.families.text.language.audit import LanguageMeasurements
from odfa11y.families.text.links.edit import linkify_plain_addresses
from odfa11y.families.text.links.urls import URI_RE, split_trailing_punctuation
from odfa11y.families.text.lists.audit import ListMeasurements
from odfa11y.families.text.references.audit import ReferenceMeasurements
from odfa11y.families.text.spec import SPEC
from odfa11y.families.text.tables.audit import TableMeasurements
from odfa11y.families.text.visibility.audit import VisibilityMeasurements
from odfa11y.families.text.visibility.reading_order import ReadingOrderMeasurements
from odfa11y.families.text.visibility.revisions import RevisionMeasurements
from odfa11y.odf.styles import derived_style_name

__all__ = [
    "SPEC",
    "URI_RE",
    "LanguageMeasurements",
    "ListMeasurements",
    "ReadingOrderMeasurements",
    "ReferenceMeasurements",
    "RevisionMeasurements",
    "TableMeasurements",
    "TextContentMeasurements",
    "TextStyleMeasurements",
    "VisibilityMeasurements",
    "derived_style_name",
    "linkify_plain_addresses",
    "split_trailing_punctuation",
    "table_targets",
]
