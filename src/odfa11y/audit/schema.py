# SPDX-License-Identifier: AGPL-3.0-only
"""Project a schema measurement into diagnostics and reconcile the retained projection."""

from collections.abc import Iterable, Mapping
from typing import Protocol

from odfa11y.audit.package import PackageMeasurements, storage_location
from odfa11y.contracts import JsonValue
from odfa11y.odf import Layout, OdfDocument, Part
from odfa11y.odf.package import PART_MEMBERS
from odfa11y.odf.schema import SCHEMA_PARTS, SchemaMeasurement, SchemaSummary, UnavailableSchema
from odfa11y.report import Location, Report
from odfa11y.rules import registry as rules
from odfa11y.rules.details import DETAIL_ITEMS


class SchemaFinding(Protocol):
    @property
    def rule_id(self) -> str: ...

    @property
    def location(self) -> Location | None: ...

    @property
    def details(self) -> Mapping[str, JsonValue]: ...


def audit_schema(document: OdfDocument, report: Report, measurement: SchemaMeasurement) -> None:
    """Project the checkpoint's edition, observations and bounded diagnostics."""
    result = measurement.for_document(document)
    summary = measurement.summary
    report.measure(
        PackageMeasurements(
            version=summary.version,
            violation_count=summary.count,
            unlocated_violation_count=summary.unlocated,
        )
    )
    if isinstance(summary, UnavailableSchema):
        reason = (
            f"No ODF schema is bundled for declared version {summary.version!r}."
            if summary.version
            else "The document declares no ODF version, so no schema applies."
        )
        report.raise_(rules.SCHEMA002, reason)
        return
    for member, violations in result.violations.items():
        if not violations:
            continue
        part = _part_of(document, member)
        location = (
            storage_location(document, part) if part is not None else Location("package", member)
        )
        version = summary.version
        message = (
            f"The document does not validate against the ODF {version} schema."
            if location.member is None
            else f"The member {location.member} does not validate against the ODF {version} schema."
        )
        report.raise_(
            rules.SCHEMA001,
            message,
            location=location,
            details={
                "count": len(violations),
                "violations": [item.message for item in violations[:DETAIL_ITEMS]],
            },
        )


def schema_diagnostics_problem(
    summary: SchemaSummary | None, findings: Iterable[SchemaFinding], layout: Layout
) -> str | None:
    """Check that retained schema findings agree with the artifact measurement."""
    members = set()
    count = 0
    unavailable = 0
    for finding in findings:
        if finding.rule_id == rules.SCHEMA002.id:
            if finding.location is not None or finding.details:
                return "A schema-unavailable notice cannot have member diagnostics."
            unavailable += 1
        elif finding.rule_id == rules.SCHEMA001.id:
            location = finding.location
            if not _valid_schema_location(location, layout) or location in members:
                return "Schema diagnostics have an invalid or repeated member location."
            members.add(location)
            total = finding.details.get("count")
            samples = finding.details.get("violations")
            if (
                type(total) is not int
                or total <= 0
                or not isinstance(samples, list | tuple)
                or len(samples) != min(total, DETAIL_ITEMS)
                or any(not isinstance(sample, str) or not sample.strip() for sample in samples)
            ):
                return "Schema diagnostics disagree with the member count or bounded samples."
            count += total
    expected_unavailable = int(isinstance(summary, UnavailableSchema))
    expected_count = (summary.count or 0) if summary is not None else 0
    if unavailable != expected_unavailable or count != expected_count:
        return "The schema count or availability disagrees with its audit findings."
    return None


def _valid_schema_location(location: Location | None, layout: Layout) -> bool:
    if location is None:
        return False
    if layout == "flat":
        return location == Location("document")
    return any(
        location.path == part.value and location.member == PART_MEMBERS[part]
        for part in SCHEMA_PARTS
    )


def _part_of(document: OdfDocument, member: str) -> Part | None:
    return next((part for part in Part if document.member_name(part) == member), None)
