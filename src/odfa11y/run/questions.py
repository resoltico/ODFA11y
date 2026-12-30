# SPDX-License-Identifier: AGPL-3.0-only
"""Derive occurrence-specific review obligations from sealed observation facts."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from odfa11y.concepts.metadata import DocumentMetadata
from odfa11y.contrast import Contrast, ContrastMeasurements, UnmeasuredContrast
from odfa11y.families import REGISTRY
from odfa11y.rules.registry import RULES
from odfa11y.run.ledger import FindingObservation, ReportObservation, RunLedger
from odfa11y.run.record import (
    FindingReference,
    QuestionArtifact,
    ReviewQuestion,
    Trace,
    TraceReference,
)

MAX_CONTEXTS = 64
_CONTEXT_RULES = {
    "GRAPHIC001": "Assess the alternative for this graphic in its context.",
    "GRAPHIC006": "Decide whether the alternative conveys the purpose of the graphic.",
    "LINK004": "Decide whether the label and nearby prose identify the link's purpose.",
    "GRAPHIC004": "Assess whether this graphic is decorative or conveys information.",
    "LINK003": "Assess the purpose of this link in its context.",
    "LANG001": "Confirm the language used at this location.",
    "LANG002": "Confirm the language and resolve the inherited declaration here.",
    "META001": "Confirm that the document title describes its subject.",
}


@dataclass(frozen=True, slots=True)
class ReviewObservation:
    """An occurrence covered by a grouped review question."""

    position: int
    text: str
    finding: FindingReference | None = None


@dataclass(frozen=True, slots=True)
class ReviewGroup:
    """The observations covered by a single detached-review answer."""

    question: ReviewQuestion
    observations: tuple[ReviewObservation, ...]


def run_questions(
    ledger: RunLedger, *, has_pdf: bool
) -> tuple[tuple[ReviewQuestion, ...], list[ReviewGroup]]:
    questions = []
    groups: list[ReviewGroup] = []
    kind = ledger.document.kind
    if kind is not None:
        for role in (QuestionArtifact.SOURCE, QuestionArtifact.CANDIDATE):
            if report := ledger.report(role.producer):
                questions.extend(
                    ReviewQuestion(item.key, item.text, role)
                    for item in REGISTRY[kind.family].review_items
                    if item.key in report.review_topics
                )
    if has_pdf:
        questions.append(
            ReviewQuestion(
                "usability",
                "Review reading order, descriptions, links and table navigation in the PDF. "
                "Record the reader, assistive technology and observations.",
                QuestionArtifact.PDF,
            )
        )
    for role in QuestionArtifact:
        if report := ledger.report(role.producer):
            questions.extend(report_questions(role, report, groups=groups))
    questions.extend(trace_questions(ledger.semantic_trace))
    return tuple(questions), groups


def report_questions(
    role: QuestionArtifact, report: ReportObservation, *, groups: list[ReviewGroup] | None = None
) -> list[ReviewQuestion]:
    """Apply the same rules to freshly observed and verified report projections."""
    questions = []
    for facts in report.facts:
        if isinstance(facts, ContrastMeasurements):
            questions.extend(_contrast_questions(role, facts.contrast, groups))
        if role is not QuestionArtifact.PDF and isinstance(facts, DocumentMetadata) and facts.title:
            questions.append(
                ReviewQuestion(
                    "title-context",
                    f"Confirm the title describes the document: {facts.title}.",
                    role,
                )
            )
    questions.extend(_context_questions(role, report.findings, groups))
    return questions


def _context_questions(
    role: QuestionArtifact,
    findings: Sequence[FindingObservation],
    groups: list[ReviewGroup] | None,
) -> list[ReviewQuestion]:
    questions = []
    remaining: dict[str, list[int]] = {}
    for index, item in enumerate(findings, 1):
        rule_id = item.rule_id
        if rule_id not in _CONTEXT_RULES:
            continue
        if len(questions) >= MAX_CONTEXTS:
            remaining.setdefault(rule_id, []).append(index)
            continue
        questions.append(
            ReviewQuestion(
                f"context.{index}.{rule_id}",
                _context_text(rule_id, item),
                role,
                FindingReference(role.producer, index, rule_id),
            )
        )
    for rule_id, positions in remaining.items():
        question = _group_question(
            role, f"context.remaining.{rule_id}", positions, f"{rule_id} finding"
        )
        questions.append(question)
        if groups is not None:
            rows = tuple(
                ReviewObservation(
                    index,
                    _context_text(rule_id, findings[index - 1]),
                    FindingReference(role.producer, index, rule_id),
                )
                for index in positions
            )
            groups.append(ReviewGroup(question, rows))
    return questions


def _context_text(rule_id: str, item: FindingObservation) -> str:
    place = item.location.path if item.location is not None else None
    text = f"{_CONTEXT_RULES[rule_id]} {RULES[rule_id].title}"
    if place:
        text += f" Location: {place}."
    details = item.details
    if isinstance(wording := details.get("wording"), (list, tuple)) and wording:
        text += " Wording: " + ", ".join(f"“{value}”" for value in wording) + "."
    if isinstance(paragraph := details.get("paragraph"), str) and paragraph:
        text += f" Paragraph excerpt: “{paragraph}”."
    return text


def _group_question(
    role: QuestionArtifact, key: str, positions: list[int], observation: str
) -> ReviewQuestion:
    first, last, count = positions[0], positions[-1], len(positions)
    return ReviewQuestion(
        f"{key}.{first}.{last}.{count}",
        f"Review every {observation} listed for {role.label} below. "
        f"The report positions run from {first} to {last}, with {count} in this group. "
        "Accept this group only after accepting every occurrence in it.",
        role,
    )


def _contrast_questions(
    role: QuestionArtifact,
    observations: Sequence[Contrast],
    groups: list[ReviewGroup] | None,
) -> list[ReviewQuestion]:
    questions = []
    remaining = []
    rows = []
    for index, row in enumerate(observations, 1):
        text = _contrast_text(row)
        if text is None:
            continue
        if len(questions) < MAX_CONTEXTS:
            questions.append(ReviewQuestion(f"contrast.{index}", text, role))
        else:
            remaining.append(index)
            if groups is not None:
                rows.append(ReviewObservation(index, text))
    if remaining:
        question = _group_question(
            role,
            "contrast.remaining",
            remaining,
            "below-minimum or unmeasured contrast observation",
        )
        questions.append(question)
        if groups is not None:
            groups.append(ReviewGroup(question, tuple(rows)))
    return questions


def _contrast_text(row: Contrast) -> str | None:
    if isinstance(row, UnmeasuredContrast):
        return f"Check unmeasured contrast at {row.location}. {row.reason}"
    if row.result == "below":
        return (
            f"Check contrast at {row.location}. Measured ratio {row.ratio}; minimum {row.minimum}."
        )
    return None


def trace_questions(observations: Iterable[Trace]) -> list[ReviewQuestion]:
    return [
        ReviewQuestion(
            f"trace.{index}",
            f"Review the {row.kind} at {row.location} in the candidate PDF. {row.detail}",
            QuestionArtifact.PDF,
            TraceReference(index),
        )
        for index, row in enumerate(observations, 1)
        if row.state in {"matched", "missing", "ambiguous", "unmeasured"}
    ]
