# SPDX-License-Identifier: AGPL-3.0-only
"""Shared page semantics with two native-family registrations."""

from odfa11y.families.pages.audit import PageMeasurements
from odfa11y.families.pages.spec import DRAWING_SPEC, PRESENTATION_SPEC

__all__ = [
    "DRAWING_SPEC",
    "PRESENTATION_SPEC",
    "PageMeasurements",
]
