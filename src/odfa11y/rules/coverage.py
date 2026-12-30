# SPDX-License-Identifier: AGPL-3.0-only
"""Versioned scope of accessibility evidence, independent of conformance claims."""

from dataclasses import dataclass, field
from typing import Literal

from odfa11y.concepts.review import ReviewTopic
from odfa11y.contracts import JsonObject, record_dict
from odfa11y.contrast import CONTRAST_PRODUCER
from odfa11y.errors import InvalidOption
from odfa11y.rules.registry import (
    CONTRAST001,
    GRAPHIC001,
    GRAPHIC006,
    HEADING001,
    HEADING003,
    LINK004,
    PDF004,
    PDF007,
    PDF008,
    PDF012,
    PDF020,
    RULES,
)

COVERAGE_VERSION = 1


@dataclass(frozen=True, slots=True)
class Coverage:
    edition: str
    criterion: str
    artifact: Literal["source", "pdf", "both"]
    assurance: Literal["machine", "human", "advisory", "outside-scope", "unassessed"]
    owner: str | None
    establishes: str


ITEMS = (
    Coverage(
        "ODF 1.4",
        "text:h",
        "source",
        "machine",
        HEADING001.id,
        "A heading has an explicit positive outline level.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.1.1",
        "source",
        "machine",
        GRAPHIC001.id,
        "An inspected graphic has an authored title or description.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.1.1",
        "both",
        "human",
        ReviewTopic.ALT_TEXT.value,
        "The description conveys the purpose of the specific graphic.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.1.1",
        "source",
        "advisory",
        GRAPHIC006.id,
        "An exact generic alternative is shown with its paragraph excerpt for human review.",
    ),
    Coverage(
        "WCAG 2.2",
        "2.4.4",
        "source",
        "advisory",
        LINK004.id,
        "An exact generic link label is shown with its paragraph excerpt for human review.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.3.1",
        "source",
        "advisory",
        HEADING003.id,
        "A skipped heading level prompts a review of the hierarchy.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.4.1",
        "both",
        "human",
        ReviewTopic.COLOUR.value,
        "Meaning conveyed by colour remains available through another cue.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.4.3",
        "both",
        "machine",
        CONTRAST_PRODUCER,
        "Contrast meets or misses the applicable ratio for the measured solid sRGB pair.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.4.3",
        "both",
        "unassessed",
        CONTRAST_PRODUCER,
        "Complex backgrounds, compositing, typography and unsupported channels require review.",
    ),
    Coverage(
        "WCAG 2.2",
        "2.4.4",
        "both",
        "human",
        ReviewTopic.LINK_PURPOSE.value,
        "The link's purpose is clear in the text or its context.",
    ),
    Coverage(
        "WCAG 2.2",
        "3.1.1 and 3.1.2",
        "both",
        "human",
        ReviewTopic.LANGUAGE.value,
        "Declared languages match the actual prose and quotations.",
    ),
    Coverage(
        "WCAG 2.2",
        "3.3.1 and 3.3.3",
        "both",
        "unassessed",
        None,
        "Whether dynamic form errors identify and explain the required correction.",
    ),
    Coverage(
        "WCAG 2.2",
        "2.2.1, 2.2.2 and 2.3.1",
        "both",
        "outside-scope",
        None,
        "Timing, motion and flash behavior in a reading application.",
    ),
    Coverage(
        "Matterhorn 1.1",
        "06 (Metadata)",
        "pdf",
        "machine",
        PDF007.id,
        "PDF/UA-1 identification was observed in the document-level XMP.",
    ),
    Coverage(
        "Matterhorn 1.1",
        "01 (Real content tagged)",
        "pdf",
        "advisory",
        PDF004.id,
        "The tag declaration is measurable. Tagged ownership is examined separately.",
    ),
    Coverage(
        "EN 301 549 v3.2.1",
        "10.1.4.3",
        "both",
        "advisory",
        CONTRAST_PRODUCER,
        "The measured contrast result applies to the bounded non-Web document sample.",
    ),
    Coverage(
        "EN 301 549 v4.1.1",
        "10.1.4.3",
        "both",
        "advisory",
        CONTRAST_PRODUCER,
        "The measured contrast result applies to the bounded WCAG 2.2 document sample.",
    ),
    Coverage(
        "WCAG2ICT",
        "Non-Web documents",
        "both",
        "human",
        None,
        "Interpretation guidance for using WCAG criteria in document review.",
    ),
    Coverage(
        "WCAG 2.2",
        "1.4.3",
        "both",
        "advisory",
        CONTRAST001.id,
        "A measured text occurrence falls below its applicable minimum.",
    ),
    Coverage(
        "Matterhorn 1.1",
        "09 (Appropriate tags)",
        "pdf",
        "advisory",
        PDF012.id,
        "A custom structure role could not be resolved.",
    ),
    Coverage(
        "Matterhorn 1.1",
        "13 (Graphics)",
        "pdf",
        "machine",
        PDF008.id,
        "An inspected Figure lacks its alternate text.",
    ),
    Coverage(
        "Matterhorn 1.1",
        "28 (Annotations)",
        "pdf",
        "machine",
        PDF020.id,
        "A link annotation lacks a description in the inspected representation.",
    ),
)


def _validate_owners() -> None:
    owners = set(RULES) | {item.value for item in ReviewTopic} | {CONTRAST_PRODUCER}
    unowned = sorted({item.owner for item in ITEMS if item.owner is not None} - owners)
    if unowned:
        message = f"Coverage references unregistered evidence: {unowned}."
        raise RuntimeError(message)


def coverage_map() -> JsonObject:
    _validate_owners()
    return {"schema_version": COVERAGE_VERSION, "entries": [record_dict(item) for item in ITEMS]}


@dataclass(frozen=True, slots=True)
class RuleExplanation:
    schema_version: Literal[1] = field(default=1, init=False)
    id: str
    title: str
    severity: str
    category: str
    coverage: tuple[Coverage, ...]

    def as_dict(self) -> JsonObject:
        return record_dict(self)


def explain_rule(rule_id: str) -> RuleExplanation:
    try:
        rule = RULES[rule_id]
    except KeyError as error:
        message = f"Unknown rule {rule_id!r}."
        raise InvalidOption(message) from error
    return RuleExplanation(
        rule.id,
        rule.title,
        rule.severity.value,
        rule.category,
        tuple(item for item in ITEMS if item.owner == rule_id),
    )
