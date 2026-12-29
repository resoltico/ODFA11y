# SPDX-License-Identifier: AGPL-3.0-only
"""Validate documents against the bundled, unmodified OASIS ODF Relax NG schemas."""

import hashlib
import json
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from weakref import ReferenceType, ref

from lxml import etree

from odfa11y.errors import PackageError, XmlParseError
from odfa11y.odf import names as xml_names
from odfa11y.odf.detect import declared_version
from odfa11y.odf.kinds import Family
from odfa11y.odf.names import NS, is_office_element
from odfa11y.odf.relaxng import CompiledRelaxNG, RelaxNGDiagnostic, compiled_relaxng
from odfa11y.odf.storage import Part
lazy from odfa11y.odf.document import DocumentCheckpoint, OdfDocument

SUPPORTED_VERSIONS = ("1.3", "1.4")
SCHEMA_DIRECTORY = Path(__file__).parent / "schemas"
SCHEMA_PARTS = (Part.CONTENT, Part.STYLES, Part.META, Part.SETTINGS, Part.MANIFEST)
FINGERPRINT_LENGTH = 16
# Attributes ODFA11y itself rewrites when it relabels a document; they must not make a
# pre-existing violation look new.
FINGERPRINT_IGNORED_ATTRIBUTES = frozenset({xml_names.OFFICE_VERSION, xml_names.MANIFEST_VERSION})


@dataclass(frozen=True, slots=True)
class _NodeLocation:
    node: etree._Element
    parent: etree._Element | None
    tag: str | None
    parent_tag: str | None
    error_type: int


@dataclass(frozen=True, slots=True)
class Violation:
    """One schema violation, identified without positions so unrelated edits keep it stable.

    ``fingerprint`` describes structural context for independent document comparisons.
    An unambiguous live location additionally retains node/context identity for one model
    lifetime, without making neighbouring metadata part of the defect identity.
    """

    message: str
    fingerprint: str | None = None
    _location: _NodeLocation | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class SchemaResult:
    """Violations found per member; ``version`` is None when the document declares none."""

    version: str | None
    available: bool
    violations: dict[str, tuple[Violation, ...]] = field(default_factory=dict)
    _scope: ReferenceType[object] | None = field(default=None, repr=False, compare=False)

    @property
    def count(self) -> int:
        """The total number of violations across members."""
        return sum(len(found) for found in self.violations.values())

    @property
    def unlocated(self) -> int:
        """How many violations could not be tied to an element."""
        return sum(v.fingerprint is None for found in self.violations.values() for v in found)

    def messages(self) -> dict[str, tuple[str, ...]]:
        """List violation messages per member.

        Returns
        -------
        dict[str, tuple[str, ...]]
            The message of every violation, member by member.

        """
        return {
            member: tuple(v.message for v in found) for member, found in self.violations.items()
        }

    def summary(self) -> SchemaSummary:
        if not self.available:
            return UnavailableSchema(self.version)
        if self.version is None:
            message = "A measured schema requires a bundled edition."
            raise PackageError(message)
        return MeasuredSchema(self.version, self.count, self.unlocated)


@dataclass(frozen=True, slots=True)
class MeasuredSchema:
    version: str
    count: int
    unlocated: int

    def __post_init__(self) -> None:
        if self.version not in SUPPORTED_VERSIONS:
            message = "A measured schema requires a bundled edition."
            raise PackageError(message)
        if (
            type(self.count) is not int
            or type(self.unlocated) is not int
            or not 0 <= self.unlocated <= self.count
        ):
            message = "Schema violation counts are inconsistent."
            raise PackageError(message)


@dataclass(frozen=True, slots=True)
class UnavailableSchema:
    version: str | None
    count: None = field(default=None, init=False)
    unlocated: None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if self.version in SUPPORTED_VERSIONS:
            message = "An unavailable schema cannot name a bundled edition."
            raise PackageError(message)


type SchemaSummary = MeasuredSchema | UnavailableSchema


@dataclass(frozen=True, slots=True)
class SchemaMeasurement:
    """Live validator details for a single owned document checkpoint."""

    _document: OdfDocument
    _checkpoint: DocumentCheckpoint
    result: SchemaResult
    summary: SchemaSummary

    def for_document(self, document: OdfDocument) -> SchemaResult:
        if (
            document is not self._document
            or document.changed_since(self._checkpoint)
            or declared_version(document) != self.result.version
        ):
            message = "The schema measurement belongs to a different document checkpoint."
            raise PackageError(message)
        return self.result


def measure_schema(document: OdfDocument) -> SchemaMeasurement:
    result = validate(document)
    return SchemaMeasurement(document, document.checkpoint(), result, result.summary())


def _validator(version: str, *, manifest: bool) -> CompiledRelaxNG:
    name = f"OpenDocument-v{version}-{'manifest-schema' if manifest else 'schema'}.rng"
    return compiled_relaxng(SCHEMA_DIRECTORY / name)


def validate(document: OdfDocument) -> SchemaResult:
    """Validate every part against the schema for the declared version.

    Violations carry no line numbers or paths, so they can be compared across edits. ODF
    parts use their declared bundled version; native and embedded MathML content uses the
    normative W3C MathML 3.0 grammar. Unsupported other foreign roots are not validated.

    Returns
    -------
    SchemaResult
        The violations per member, or ``available=False`` when no schema is bundled.

    """
    version = declared_version(document)
    if version not in SUPPORTED_VERSIONS:
        return SchemaResult(version=version, available=False)
    violations: dict[str, tuple[Violation, ...]] = {}
    checked: set[str] = set()
    for part in SCHEMA_PARTS:
        member = document.member_name(part)
        if member is None or member in checked:
            continue
        checked.add(member)
        try:
            tree = document.tree(part)
        except XmlParseError:
            continue  # not well-formed: reported separately, nothing to validate
        errors = []
        for validator, content in _models(document, part, tree, version):
            errors.extend(_violation(tree, error) for error in validator.check(content))
        if errors:
            violations[member] = tuple(errors)
    return SchemaResult(
        version=version, available=True, violations=violations, _scope=ref(document)
    )


def _models(
    document: OdfDocument, part: Part, tree: etree._ElementTree, version: str
) -> list[tuple[CompiledRelaxNG, etree._Element | etree._ElementTree]]:
    models = []
    office = is_office_element(tree.getroot())
    if part is Part.MANIFEST or office:
        models.append((_validator(version, manifest=part is Part.MANIFEST), tree))
    if part is Part.CONTENT:
        roots = list(tree.iter(f"{{{NS['math']}}}math"))
        if not office and document.kind is not None and document.kind.family is Family.FORMULA:
            roots = [tree.getroot()]
        if roots:
            validator = compiled_relaxng(SCHEMA_DIRECTORY / "mathml/mathml3.rng")
            models.extend((validator, root) for root in roots)
    return models


def regressions(before: SchemaResult, after: SchemaResult) -> dict[str, tuple[str, ...]]:
    """Find violations present after an edit that were not present before it.

    One live document uses reported node/context identity, so unrelated metadata does not
    create a defect and an equal message on another node remains new. Independent snapshots
    retain structural fingerprints. Unlocated diagnostics fall back to multiplicities.
    libxml2 can report only the first error in a failing model; this is not conformance proof.

    Returns
    -------
    dict[str, tuple[str, ...]]
        New violation messages per member; empty when nothing regressed.

    """
    source = before._scope() if before._scope is not None else None
    live = source is not None and after._scope is not None and after._scope() is source
    found: dict[str, tuple[str, ...]] = {}
    for member, current in after.violations.items():
        extra = Counter(_identity(v, live) for v in current) - Counter(
            _identity(v, live) for v in before.violations.get(member, ())
        )
        if extra:
            found[member] = tuple(sorted(message for message, _ in extra.elements()))
    return found


def _identity(violation: Violation, live: bool) -> tuple[str, _NodeLocation | str | None]:
    location = violation._location if live else None
    return violation.message, location if location is not None else violation.fingerprint


def _violation(tree: etree._ElementTree, error: RelaxNGDiagnostic) -> Violation:
    elements = _locations(tree, error.path)
    element = elements[0] if elements else None
    location = None
    if len(elements) == 1 and element is not None:
        parent = element.getparent()
        location = _NodeLocation(element, parent, _tag(element), _tag(parent), error.code)
    return Violation(
        error.message,
        None if element is None else _fingerprint(error.message, element),
        location,
    )


def _locations(tree: etree._ElementTree, path: str | None) -> tuple[etree._Element, ...]:
    if not path:
        return ()
    namespaces = {prefix: uri for prefix, uri in tree.getroot().nsmap.items() if prefix}
    try:
        found = tree.xpath(path, namespaces=namespaces)
    except etree.XPathError:
        return ()
    if isinstance(found, list) and all(isinstance(node, etree._Element) for node in found):
        return tuple(found)
    return ()


def _fingerprint(message: str, element: etree._Element) -> str:
    parent = element.getparent()
    payload = [
        message,
        _tag(element),
        sorted(
            (key, value)
            for key, value in element.attrib.items()
            if key not in FINGERPRINT_IGNORED_ATTRIBUTES
        ),
        _tag(parent),
        _tag(element.getprevious()),
        _tag(element.getnext()),
    ]
    digest = hashlib.sha256(json.dumps(payload, ensure_ascii=True).encode("utf-8"))
    return digest.hexdigest()[:FINGERPRINT_LENGTH]


def _tag(element: etree._Element | None) -> str | None:
    if element is None:
        return None
    return element.tag if isinstance(element.tag, str) else "#node"


def provenance() -> dict[str, dict[str, str]]:
    """Read the bundled schemas' source URLs and verify their SHA-256 digests.

    Returns
    -------
    dict[str, dict[str, str]]
        File name to its source URL and digest.

    Raises
    ------
    ValueError
        A bundled file no longer matches its recorded digest.

    """
    recorded = tomllib.loads((SCHEMA_DIRECTORY / "PROVENANCE.toml").read_text(encoding="utf-8"))
    result: dict[str, dict[str, str]] = {}
    for name, entry in recorded.items():
        actual = hashlib.sha256((SCHEMA_DIRECTORY / name).read_bytes()).hexdigest()
        if actual != entry["sha256"]:
            msg = f"Bundled schema {name} does not match its recorded SHA-256"
            raise ValueError(msg)
        result[name] = {"url": entry["url"], "sha256": actual}
    return result
