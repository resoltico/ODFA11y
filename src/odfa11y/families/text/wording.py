# SPDX-License-Identifier: AGPL-3.0-only
"""Flag generic authored wording for human review in its Writer paragraph."""

from collections.abc import Iterator

from lxml import etree
from wcwidth import iter_graphemes

from odfa11y.concepts import visible_words
from odfa11y.families.text.links.prose import prose_events
from odfa11y.odf import names as xml_names
from odfa11y.report import Location, Report
from odfa11y.rules.registry import GRAPHIC006, LINK004, Rule

_GRAPHIC_LABELS = frozenset({"image", "picture", "graphic", "photo", "photograph", "illustration"})
_LINK_LABELS = frozenset({"click here", "here", "read more", "learn more", "more", "this link"})
_SIDE_LIMIT = 118


class _ParagraphProse:
    def __init__(self, block: etree._Element) -> None:
        self.clusters: list[str] = []
        self.offsets: dict[etree._Element, int] = {}
        slots: list[str] = []
        for owner, slot in prose_events(block):
            if slot is None:
                self._append(slots)
                slots.clear()
                self.offsets[owner] = len(self.clusters)
            else:
                slots.append(getattr(owner, slot) or "")
        self._append(slots)

    def _append(self, slots: list[str]) -> None:
        prose = " ".join("".join(slots).split())
        if prose:
            if self.clusters:
                self.clusters.append(" ")
            self.clusters.extend(iter_graphemes(prose))

    def excerpt(self, element: etree._Element, block: etree._Element) -> str:
        anchor: etree._Element | None = element
        while anchor is not None and anchor is not block and anchor not in self.offsets:
            anchor = anchor.getparent()
        if anchor is None or anchor is block:
            return ""
        offset = self.offsets[anchor]
        before = _nearby(self.clusters[index] for index in range(offset - 1, -1, -1))
        after = _nearby(self.clusters[index] for index in range(offset, len(self.clusters)))
        sides = "".join(reversed(before)).strip(), "".join(after).strip()
        return " … ".join(filter(None, sides))


class WordingReview:
    """Keep the text of each relevant paragraph available for its review occurrences."""

    def __init__(self, report: Report) -> None:
        self._report = report
        self._paragraphs: dict[etree._Element, _ParagraphProse] = {}

    def graphic(
        self, frame: etree._Element, location: Location, title: str | None, description: str | None
    ) -> None:
        alternatives = tuple(
            dict.fromkeys(
                value.strip() for value in (title, description) if value and value.strip()
            )
        )
        if alternatives and all(_generic(value, _GRAPHIC_LABELS) for value in alternatives):
            self._observe(GRAPHIC006, frame, location, alternatives)

    def link(self, link: etree._Element, location: Location) -> None:
        label = visible_words(link)
        if _generic(label, _LINK_LABELS):
            self._observe(LINK004, link, location, (label,))

    def _observe(
        self, rule: Rule, element: etree._Element, location: Location, wording: tuple[str, ...]
    ) -> None:
        self._report.raise_(
            rule,
            location=location,
            details={"wording": list(wording), "paragraph": self._paragraph(element)},
        )

    def _paragraph(self, element: etree._Element) -> str:
        block = next(element.iterancestors(xml_names.TEXT_P, xml_names.TEXT_H), None)
        if block is None:
            return ""
        if block not in self._paragraphs:
            self._paragraphs[block] = _ParagraphProse(block)
        return self._paragraphs[block].excerpt(element, block)


def _generic(value: str, vocabulary: frozenset[str]) -> bool:
    return " ".join(value.casefold().split()).strip(" .!?:…") in vocabulary


def _nearby(clusters: Iterator[str]) -> list[str]:
    parts: list[str] = []
    length = 0
    for cluster in clusters:
        if length + len(cluster) >= _SIDE_LIMIT:
            parts.append("…")
            break
        parts.append(cluster)
        length += len(cluster)
    return parts
