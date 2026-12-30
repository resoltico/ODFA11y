# SPDX-License-Identifier: AGPL-3.0-only
"""Render recorded evidence as a static, printable HTML checklist."""

from collections.abc import Iterator
from html import escape
from urllib.parse import quote

from odfa11y.evidence.paths import unsafe_reason
from odfa11y.evidence.redact import Redactor
from odfa11y.run.ledger import ArtifactRole
from odfa11y.run.questions import ReviewObservation
from odfa11y.run.record import FindingReference, QuestionArtifact, ReviewQuestion, TraceReference
from odfa11y.run.review_plan import Advisory, ReviewFinding, RunReview

__all__ = ["render_review"]

_STYLE = """<style>
:root { color-scheme: light; font-family: system-ui, sans-serif; color: #172b35;
  background: #edf2f2; line-height: 1.55; }
* { box-sizing: border-box; }
body { margin: 0; overflow-wrap: anywhere; }
header { background: white; border-block-end: 1px solid #c7d7da; }
main, .heading { max-inline-size: 64rem; margin-inline: auto;
  padding: 1.1rem clamp(.8rem, 3.5vw, 2rem); }
h1, h2, h3 { line-height: 1.25; margin: .25rem 0 .55rem; }
h1 { font-size: clamp(1.65rem, 4vw, 2.45rem); letter-spacing: -.025em; }
h2 { font-size: 1.4rem; }
h3 { font-size: 1.1rem; margin-block-start: 1rem; }
p { margin: .35rem 0 .8rem; }
.subject { font-size: 1.12rem; }
.profile { color: #425963; font-weight: 650; }
a { color: #005164; text-underline-offset: .21em; }
a:focus-visible, summary:focus-visible, main:focus, .stage:focus {
  outline: 3px solid #005164; outline-offset: 3px;
}
:target { scroll-margin-block: .8rem; }
.skip { position: absolute; z-index: 1; transform: translateY(-160%); background: white;
  padding: .5rem; inset-inline-start: .7rem; }
.skip:focus { transform: translateY(.35rem); }
nav ul { display: flex; flex-wrap: wrap; gap: .45rem 1.15rem; list-style: none;
  padding: 0; margin: .85rem 0 .15rem; }
nav li { margin: 0; }
.status { background: #e7f2f2; border-inline-start: .38rem solid #005164; }
.status[data-state="blocked"] { background: #fff0e9; border-inline-start-color: #9c3d26; }
.status p:last-child { margin-block-end: 0; }
section { background: white; border: 1px solid #c7d7da; border-radius: .65rem;
  padding: clamp(.7rem, 2.5vw, 1.25rem); margin-block-end: 1rem; }
ul, ol { padding-inline-start: 1.4rem; margin-block: .5rem 0; }
li { margin-block: .45rem; }
.obligation { padding-block: .3rem; }
small { color: #425963; }
code { font-family: ui-monospace, monospace; }
summary { font-weight: 650; cursor: pointer; padding: .55rem 0; }
.stage { padding-block: .85rem; border-block-start: 1px solid #c7d7da; }
.stage h3 { margin-block: 0 .1rem; }
.stage-facts { display: grid; gap: .55rem 1rem; margin-block: .55rem 0; }
.stage-facts dt { font-weight: 650; }
.stage-facts dd { margin-inline: 0; }
.stage-detail { grid-column: 1 / -1; }
@media (min-width: 45rem) {
  .stage-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media forced-colors: active {
  a:focus-visible, summary:focus-visible, main:focus, .stage:focus {
    outline-color: Highlight;
  }
  section, .stage { border-color: CanvasText; }
}
@media print {
  :root { background: white; color: black; }
  .skip, nav { display: none; }
  main, .heading { max-inline-size: none; padding: .6em 0; }
  section { background: white; }
  h2, h3 { break-after: avoid; }
  li, .stage { break-inside: avoid; }
  li:has(ul) { break-inside: auto; }
}
</style>"""


def render_review(review: RunReview, redactor: Redactor) -> str:
    """Render a recorded view without implying that review or verification has occurred."""
    source = _text(review.source_name, redactor)
    ready = review.readiness.state == "ready"
    checklist = review.readiness.checklist.heading
    sections = (
        (("artifacts", "Artifacts"), ("checklist", checklist), ("findings", "Findings"))
        if ready
        else (("findings", "Findings"), ("checklist", checklist), ("artifacts", "Artifacts"))
    )
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'\">",
        f"<title>Recorded run evidence · {source}</title>",
        _STYLE,
        "</head><body>",
        '<a class="skip" href="#main">Skip to main content</a>',
        '<header><div class="heading">',
        "<h1>Recorded run evidence</h1>",
        f'<p class="subject">Review for <bdi>{source}</bdi></p>',
        f'<p class="profile">{review.profile.label}</p>',
        '<nav aria-label="Evidence sections"><ul>',
    ]
    for anchor, label in (*sections, ("stages", "Run stages")):
        lines.append(f'<li><a href="#{anchor}">{label}</a></li>')
    lines.extend(["</ul></nav></div></header>", '<main id="main" tabindex="-1">'])
    lines.extend(_status(review, redactor))
    renderers = {"findings": _findings, "checklist": _checklist, "artifacts": _artifacts}
    for section, _label in sections:
        lines.extend(renderers[section](review, redactor))
    lines.extend(_stages(review, redactor))
    lines.append("</main></body></html>")
    return "\n".join(lines) + "\n"


def _text(value: object, redactor: Redactor) -> str:
    text = " ".join(redactor.text(str(value)).split())
    return escape(text)


def _literal(value: object, redactor: Redactor) -> str:
    return f"<bdi>{_text(value, redactor)}</bdi>"


def _fragment(id_: str) -> str:
    return "#" + quote(id_, safe="")


def _status(review: RunReview, redactor: Redactor) -> Iterator[str]:
    readiness = review.readiness
    yield (
        f'<section class="status" data-state="{readiness.state}" aria-labelledby="readiness">'
        f'<h2 id="readiness">{readiness.label}</h2>'
    )
    yield f"<p>{_text(readiness.reason, redactor)}</p>"
    yield f"<p><strong>Next step</strong> {readiness.remedy.action.meaning}</p>"
    if readiness.stage:
        reference = _fragment(f"stage-{readiness.stage.value}")
        yield f'<p><a href="{reference}">{readiness.stage.label} stage</a></p>'
    yield (
        "<p>This page records what was observed during the run. Verify the bundle to check "
        "current integrity and distribution disposition. A declared reviewer and matching "
        "hashes do not authenticate the reviewer or establish origin.</p></section>"
    )


def _finding(finding: ReviewFinding, review: RunReview, redactor: Redactor) -> str:
    item = finding.observation
    reference = finding.reference
    stage_label = reference.stage.label
    stage_url = _fragment(f"stage-{reference.stage.value}")
    context = f" · {_literal(item.location.label, redactor)}" if item.location is not None else ""
    identity = (
        f' · <a href="{_fragment(reference.id)}">'
        f"{review.readiness.checklist.exception_link.format(position=reference.position)}</a>"
        if reference.id in review.admissible_advisories
        else f" · <code>{escape(reference.id)}</code>"
    )
    return (
        f'<li id="{escape(reference.anchor, quote=True)}">'
        f"<strong>{item.severity.label} {item.rule_id}</strong> "
        f'{_literal(item.message, redactor)}<br><small><a href="{stage_url}">'
        f"{stage_label}</a>{context}{identity}</small></li>"
    )


def _findings(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="findings" aria-labelledby="findings-heading">'
    yield '<h2 id="findings-heading">Findings and decisions</h2>'
    remediation = review.remediation
    if not review.findings and not (remediation and remediation.unanswered):
        yield "<p>No findings or unresolved plan decisions were recorded.</p>"
    if review.findings:
        yield from _finding_groups(review, redactor)
    if remediation and remediation.unanswered:
        yield "<h3>Unresolved plan decisions</h3>"
        yield "<ul>"
        for item in remediation.unanswered:
            state = "Declined" if item.declined else "Unanswered"
            target = f" at {_literal(item.target, redactor)}" if item.target is not None else ""
            yield f"<li>{state} {_literal(item.kind_id, redactor)}{target}</li>"
        yield "</ul>"
    if review.semantic_trace:
        yield "<details><summary>Semantic traces by occurrence</summary><ul>"
        for position, trace in enumerate(review.semantic_trace, 1):
            yield (
                f'<li id="trace-{position}"><strong>{trace.label}</strong> '
                f"{_literal(trace.location, redactor)}. {_literal(trace.detail, redactor)} "
                f'<a href="#stage-audit-pdf">PDF audit</a></li>'
            )
        yield "</ul></details>"
    yield "</section>"


def _finding_groups(review: RunReview, redactor: Redactor) -> Iterator[str]:
    blocker = review.readiness.stage
    primary, remaining = [], []
    for finding in review.findings:
        (primary if finding.reference.stage is blocker else remaining).append(finding)
    if blocker and primary:
        yield f"<h3>{blocker.label} findings</h3>"
        yield "<ul>"
        for finding in primary:
            yield _finding(finding, review, redactor)
        yield "</ul>"
    if remaining:
        if primary:
            yield "<h3>Other findings</h3>"
        yield "<ul>"
        for finding in remaining:
            yield _finding(finding, review, redactor)
        yield "</ul>"


def _question(
    question: ReviewQuestion, observations: tuple[ReviewObservation, ...], redactor: Redactor
) -> Iterator[str]:
    yield (
        f'<li class="obligation" id="{escape(question.id, quote=True)}">'
        f"{_literal(question.text, redactor)}<br>"
        f"<small><code>{escape(question.id)}</code></small>"
    )
    if isinstance(question.reference, FindingReference):
        finding = question.reference
        yield (
            f' <a href="{_fragment(finding.anchor)}">'
            f"Finding {finding.rule_id} at position {finding.position}</a>"
        )
    elif isinstance(question.reference, TraceReference):
        yield f' <a href="{_fragment(question.reference.anchor)}">Semantic trace</a>'
    if observations:
        yield "<ul>"
        for row in observations:
            finding = (
                f' <a href="{_fragment(row.finding.anchor)}">Finding at position {row.position}</a>'
                if row.finding
                else ""
            )
            yield (
                f'<li data-position="{row.position}">Position {row.position}. '
                f"{_literal(row.text, redactor)}{finding}</li>"
            )
        yield "</ul>"
    yield "</li>"


def _checklist(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="checklist" aria-labelledby="checklist-heading">'
    wording = review.readiness.checklist
    yield f'<h2 id="checklist-heading">{wording.heading}</h2>'
    yield (
        f"<p>Review questions: {len(review.items)}. "
        f"{wording.exception_count}: {len(review.admissible_advisories)}.</p>"
    )
    if note := review.readiness.checklist_note:
        yield f"<p>{note}</p>"
    groups = {group.question.id: group.observations for group in review.groups}
    questions_by_role: dict[str, list[ReviewQuestion]] = {}
    exceptions_by_role: dict[str, list[Advisory]] = {}
    for question in review.items:
        questions_by_role.setdefault(question.artifact, []).append(question)
    for advisory in review.advisories:
        if advisory.id in review.admissible_advisories:
            exceptions_by_role.setdefault(advisory.artifact, []).append(advisory)
    roles = (
        *((role.value, role.label) for role in QuestionArtifact),
        ("source-and-candidate-pdfs", "Source and candidate PDFs"),
    )
    for role, name in roles:
        questions = questions_by_role.get(role)
        exceptions = exceptions_by_role.get(role, ())
        if not (questions or exceptions):
            continue
        yield f'<h3 id="{role}-checks">{name}</h3>'
        if questions:
            producer = questions[0].producer
            yield f'<p><a href="{_fragment(f"stage-{producer.value}")}">{producer.label}</a></p>'
        yield "<ul>"
        for question in questions or ():
            yield from _question(question, groups.get(question.id, ()), redactor)
        for advisory in exceptions:
            yield (
                f'<li class="obligation" id="{escape(advisory.id, quote=True)}">'
                f"<strong>{wording.exception_row}</strong>"
                f"{'. ' + wording.exception_instruction if wording.exception_instruction else ''}"
                f"<br><small><code>{escape(advisory.id)}</code></small> "
                f'<a href="{_fragment(advisory.finding.anchor)}">'
                f"Finding {advisory.rule} at position {advisory.position} · "
                f"{advisory.stage.label}</a></li>"
            )
        yield "</ul>"
    yield "</section>"


def _artifacts(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="artifacts" aria-labelledby="artifacts-heading">'
    yield '<h2 id="artifacts-heading">Artifacts</h2>'
    yield "<p>Open retained documents as untrusted inputs.</p>"
    yield "<ul>"
    priority = (ArtifactRole.CANDIDATE_PDF, ArtifactRole.CANDIDATE)
    # Candidate artifacts are the first task for a ready review; preserve other inventory order.
    entries = [item for item in review.artifacts if item.role is not ArtifactRole.REVIEW_SHEET]
    if review.readiness.state == "ready":
        entries = [
            *(item for role in priority for item in entries if item.role is role),
            *(item for item in entries if item.role not in priority),
        ]
    for entry in entries:
        label = entry.role.label
        if entry.index is not None:
            label = f"{label} for page {entry.index}"
        if unsafe_reason(entry.name) is not None:
            yield f"<li>{label} is unavailable.</li>"
            continue
        url = "/".join(quote(part, safe="") for part in entry.name.split("/"))
        yield (
            f'<li><a href="{escape(url, quote=True)}">{label} · '
            f"{_literal(entry.name, redactor)}</a></li>"
        )
    present = {item.role for item in entries}
    for role in priority:
        if role not in present:
            yield f"<li>{role.label} was not retained.</li>"
    yield "</ul></section>"


def _stages(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="stages" aria-labelledby="stages-heading">'
    yield '<h2 id="stages-heading">Run stages</h2>'
    for stage in review.stages:
        detail = _literal(stage.detail, redactor)
        if stage.failure:
            detail += "".join(
                f"<p>{_literal(item, redactor)}</p>" for item in stage.failure.problems
            )
            if remedy := stage.failure.remedy:
                detail += f"<p>{_literal(remedy.action.meaning, redactor)}</p>"
                if remedy.target:
                    detail += f"<p>{_literal(remedy.target, redactor)}</p>"
                if remedy.detail:
                    detail += f"<p>{_literal(remedy.detail, redactor)}</p>"
        yield (
            f'<div class="stage" id="{stage.anchor}" role="group" '
            f'aria-labelledby="{stage.anchor}-heading" tabindex="-1">'
            f'<h3 id="{stage.anchor}-heading">{stage.name.label}</h3>'
            f"<small><code>{stage.name.value}</code></small>"
            '<dl class="stage-facts">'
            f"<div><dt>Completion</dt><dd>{stage.completion.label}</dd></div>"
            f"<div><dt>Gate</dt><dd>{stage.gate.label}</dd></div>"
            f'<div class="stage-detail"><dt>Recorded detail</dt><dd>{detail}</dd></div>'
            "</dl></div>"
        )
    if review.remediation and review.remediation.edits:
        yield "<h3>Remediation outcomes</h3><ul>"
        for edit in review.remediation.edits:
            target = f" at {_literal(edit.target, redactor)}" if edit.target else ""
            yield f"<li>{_literal(edit.kind_id, redactor)}{target} · {edit.label}</li>"
        yield "</ul>"
    yield "</section>"
