# SPDX-License-Identifier: AGPL-3.0-only
"""Derive occurrence-specific review obligations from sealed observation facts."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from odfa11y.contracts import record_dict
from odfa11y.contrast import CONTRAST_PRODUCER
from odfa11y.families import REGISTRY
from odfa11y.progress import Stage
from odfa11y.rules.registry import RULES
from odfa11y.run.ledger import ArtifactRole as SealedRole
from odfa11y.run.ledger import RunLedger
from odfa11y.run.record import ReviewQuestion

type ArtifactRole = Literal["source", "candidate", "pdf"]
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
class ReviewGroup:
    """The observations covered by a single detached-review answer."""

    question: ReviewQuestion
    observations: tuple[tuple[int, str], ...]


def run_questions(ledger: RunLedger) -> tuple[tuple[ReviewQuestion, ...], list[ReviewGroup]]:
    questions = []
    groups: list[ReviewGroup] = []
    kind = ledger.document.kind
    if kind is not None:
        for stage, role in (
            (Stage.AUDIT_SOURCE, "source"),
            (Stage.AUDIT_REMEDIATED, "candidate"),
        ):
            if report := ledger.report(stage):
                questions.extend(
                    ReviewQuestion(item.key, item.text, role)
                    for item in REGISTRY[kind.family].review_items
                    if item.key in report.review_topics
                )
    if ledger.artifact(SealedRole.CANDIDATE_PDF):
        questions.append(
            ReviewQuestion(
                "usability",
                "Review reading order, descriptions, links and table navigation in the PDF. "
                "Record the reader, assistive technology and observations.",
                "pdf",
            )
        )
    for stage, role in (
        (Stage.AUDIT_SOURCE, "source"),
        (Stage.AUDIT_REMEDIATED, "candidate"),
        (Stage.AUDIT_PDF, "pdf"),
    ):
        if report := ledger.report(stage):
            questions.extend(report_questions(role, record_dict(report), groups=groups))
    questions.extend(trace_questions(record_dict(trace) for trace in ledger.semantic_trace))
    return tuple(questions), groups


def report_questions(
    role: ArtifactRole, report: Mapping[str, object], *, groups: list[ReviewGroup] | None = None
) -> list[ReviewQuestion]:
    """Apply the same rules to freshly observed and verified report projections."""
    questions = []
    for facts in _mappings(report.get("facts")):
        if facts.get("producer") == CONTRAST_PRODUCER:
            questions.extend(_contrast_questions(role, _mappings(facts.get("contrast")), groups))
        if role != "pdf" and facts.get("producer") == "odf-metadata" and facts.get("title"):
            questions.append(
                ReviewQuestion(
                    "title-context",
                    f"Confirm the title describes the document: {facts['title']}.",
                    role,
                )
            )
    questions.extend(_context_questions(role, _mappings(report.get("findings")), groups))
    return questions


def _context_questions(
    role: ArtifactRole, findings: list[Mapping[str, object]], groups: list[ReviewGroup] | None
) -> list[ReviewQuestion]:
    questions = []
    remaining: dict[str, list[int]] = {}
    for index, item in enumerate(findings, 1):
        rule_id = item.get("rule_id")
        if not isinstance(rule_id, str) or rule_id not in _CONTEXT_RULES:
            continue
        if len(questions) >= MAX_CONTEXTS:
            remaining.setdefault(rule_id, []).append(index)
            continue
        questions.append(
            ReviewQuestion(f"context.{index}.{rule_id}", _context_text(rule_id, item), role)
        )
    for rule_id, positions in remaining.items():
        question = _group_question(
            role, f"context.remaining.{rule_id}", positions, f"{rule_id} finding"
        )
        questions.append(question)
        if groups is not None:
            rows = tuple(
                (index, _context_text(rule_id, findings[index - 1])) for index in positions
            )
            groups.append(ReviewGroup(question, rows))
    return questions


def _context_text(rule_id: str, item: Mapping[str, object]) -> str:
    location = item.get("location")
    place = location.get("path") if isinstance(location, dict) else None
    text = f"{_CONTEXT_RULES[rule_id]} {RULES[rule_id].title}"
    if place:
        text += f" Location: {place}."
    details = item.get("details")
    if isinstance(details, Mapping):
        if isinstance(wording := details.get("wording"), list) and wording:
            text += " Wording: " + ", ".join(f"“{value}”" for value in wording) + "."
        if isinstance(paragraph := details.get("paragraph"), str) and paragraph:
            text += f" Paragraph excerpt: “{paragraph}”."
    return text


def _group_question(
    role: ArtifactRole, key: str, positions: list[int], observation: str
) -> ReviewQuestion:
    first, last, count = positions[0], positions[-1], len(positions)
    return ReviewQuestion(
        f"{key}.{first}.{last}.{count}",
        f"In the {role} report in run.json, review every {observation} "
        f"within positions {first} through {last} (count: {count}; positions start at 1). "
        "Accept this group only after accepting every occurrence in it.",
        role,
    )


def _contrast_questions(
    role: ArtifactRole, observations: list[Mapping[str, object]], groups: list[ReviewGroup] | None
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
                rows.append((index, text))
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


def _contrast_text(row: Mapping[str, object]) -> str | None:
    if row.get("state") == "unmeasured":
        return f"Check unmeasured contrast at {row.get('location')}. {row.get('reason')}"
    if row.get("state") == "measured" and row.get("result") == "below":
        return (
            f"Check contrast at {row.get('location')}. "
            f"Measured ratio {row.get('ratio')}; minimum {row.get('minimum')}."
        )
    return None


def trace_questions(observations: Iterable[Mapping[str, object]]) -> list[ReviewQuestion]:
    return [
        ReviewQuestion(
            f"trace.{index}",
            f"Review {row.get('kind')} at {row.get('location')} in the candidate PDF. "
            f"{row.get('detail')}",
            "pdf",
        )
        for index, row in enumerate(observations, 1)
        if row.get("state") in {"matched", "missing", "ambiguous", "unmeasured"}
    ]


def _mappings(value: object) -> list[Mapping[str, object]]:
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, (list, tuple))
        else []
    )
