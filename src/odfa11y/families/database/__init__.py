# SPDX-License-Identifier: AGPL-3.0-only
"""Offline assurance for standard OpenDocument database declarations."""

from odfa11y.families.database.audit import DatabaseMeasurements
from odfa11y.families.database.spec import SPEC

__all__ = [
    "SPEC",
    "DatabaseMeasurements",
]
