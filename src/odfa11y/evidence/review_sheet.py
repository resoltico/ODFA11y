# SPDX-License-Identifier: AGPL-3.0-only
"""Render a static, printable review sheet from the admitted run projection."""

from collections.abc import Iterator
from html import escape
from urllib.parse import quote

from odfa11y.evidence.redact import Redactor
from odfa11y.run.review_plan import RunReview

__all__ = ["render_review"]

_STYLE = """<style>
:root { color-scheme: light; font-family: system-ui, sans-serif; color: #192b38;
  background: #f3f6f7; line-height: 1.5; }
* { box-sizing: border-box; }
body { margin: 0; overflow-wrap: anywhere; }
header { background: white; border-bottom: 1px solid #d6e0e4; }
main, .heading { max-width: 62rem; margin-inline: auto; padding: 1.35rem clamp(1rem, 3.5vw, 2rem); }
h1, h2, h3 { line-height: 1.2; margin: .25rem 0 .55rem; }
h1 { font-size: clamp(1.45rem, 4vw, 2.2rem); }
h2 { font-size: 1.35rem; }
h3 { font-size: 1.08rem; margin-block-start: 1rem; }
p { margin: .35rem 0 .8rem; }
a { color: #075466; text-underline-offset: .21em; }
a:focus-visible, summary:focus-visible, main:focus {
  outline: 3px solid #075466; outline-offset: 3px;
}
.skip { position: absolute; transform: translateY(-160%); background: white; padding: .5rem; }
.skip:focus { transform: translateY(0); }
nav { display: flex; flex-wrap: wrap; gap: .45rem 1.2rem; }
.status { background: #edf5f7; border-inline-start: .35rem solid #075466; }
.status[data-state="blocked"] { background: #fff1ed; border-inline-start-color: #a93d28; }
.status p:last-child { margin-block-end: 0; }
section { background: white; border: 1px solid #d6e0e4; border-radius: .65rem;
  padding: clamp(.7rem, 2.2vw, 1rem); margin-block-end: 1rem; }
ul, ol { padding-inline-start: 1.4rem; margin-block: .6rem 0; }
li { margin-block: .4rem; }
small { color: #425765; }
code { font-family: ui-monospace, monospace; }
summary { font-weight: 650; cursor: pointer; padding: .55rem 0; }
table { border-collapse: collapse; width: 100%; }
caption { margin-block-end: .4rem; text-align: start; }
th, td { padding: .35em; border-block-end: 1px solid #d6e0e4;
  text-align: start; vertical-align: top; }
@media forced-colors: active {
  a:focus-visible, summary:focus-visible, main:focus { outline-color: Highlight; }
  section, th, td { border-color: CanvasText; }
}
@media print {
  :root { background: white; color: black; }
  .skip, nav { display: none; }
  main, .heading { max-width: none; padding: .6em 0; }
  h2, h3, caption { break-after: avoid; }
  li, tr { break-inside: avoid; }
}
</style>"""

_ARTIFACT_LABELS = {
    "ledger": "Run ledger",
    "candidate": "Guarded candidate document",
    "source-pdf": "Source PDF",
    "candidate-pdf": "Candidate PDF",
    "validator-report": "Retained veraPDF report",
    "diff-image": "Rendered difference image",
}


def render_review(review: RunReview, redactor: Redactor) -> str:
    """Render a recorded view without making claims about current evidence."""
    source = _text(review.source_name, redactor)
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'\">",
        f"<title>ODFA11y review · {source}</title>",
        _STYLE,
        "</head><body>",
        '<a class="skip" href="#main">Skip to review</a>',
        '<header><div class="heading">',
        f"<h1>Review for <bdi>{source}</bdi></h1>",
        f"<p>{review.profile.value} profile</p>",
        '<nav aria-label="Review sections">'
        '<a href="#findings">Findings</a><a href="#checklist">Human checklist</a>'
        '<a href="#artifacts">Artifacts</a><a href="#stages">Run stages</a></nav>',
        "</div></header>",
        '<main id="main" tabindex="-1">',
        f'<section class="status" data-state="{review.readiness.state}" '
        'aria-labelledby="readiness">',
        f'<h2 id="readiness">{review.readiness.label}</h2>',
        f"<p>{review.readiness.reason}</p>",
        f"<p>{review.readiness.action}</p>",
        "<p>This sheet records the run. Use <code>odfa11y evidence verify</code> "
        "with the bundle directory to inspect current integrity and disposition.</p>",
        "</section>",
        *_findings(review, redactor),
        *_checklist(review, redactor),
        *_artifacts(review, redactor),
        *_stages(review, redactor),
        "</main></body></html>",
    ]
    return "\n".join(lines) + "\n"


def _text(value: object, redactor: Redactor) -> str:
    text = " ".join(redactor.text(str(value)).split())
    return escape(text)


def _literal(value: object, redactor: Redactor) -> str:
    return f"<bdi>{_text(value, redactor)}</bdi>"


def _fragment(id_: str) -> str:
    return "#" + quote(id_, safe="")


def _findings(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="findings" aria-labelledby="findings-heading">'
    yield '<h2 id="findings-heading">Findings and decisions</h2>'
    advisories = review.admissible_advisories
    remediation = review.remediation
    if not review.findings and not (remediation and remediation.unanswered):
        yield "<p>No errors, warnings or unanswered plan decisions were recorded.</p>"
    if review.findings:
        yield "<ul>"
        for finding in review.findings:
            item = finding.observation
            kind = "Advisory warning" if finding.id in advisories else item.severity.value.title()
            stage_url = _fragment(f"stage-{finding.stage.value}")
            context = (
                f" · {_literal(item.location.label, redactor)}" if item.location is not None else ""
            )
            yield (
                f'<li id="{escape(finding.id, quote=True)}"><strong>{kind} {item.rule_id}</strong> '
                f'{_literal(item.message, redactor)}<br><small><a href="{stage_url}">'
                f"{finding.stage.label}</a>{context} · <code>{escape(finding.id)}</code>"
                "</small></li>"
            )
        yield "</ul>"
    if remediation and remediation.unanswered:
        yield "<h3>Unresolved plan decisions</h3>"
        yield "<ul>"
        for item in remediation.unanswered:
            state = "Declined" if item.declined else "Unanswered"
            target = f" at {_literal(item.target, redactor)}" if item.target is not None else ""
            yield f"<li>{state} {_literal(item.kind_id, redactor)}{target}</li>"
        yield "</ul>"
    if review.semantic_trace:
        yield "<h3>Semantic traces</h3>"
        yield "<ul>"
        for position, trace in enumerate(review.semantic_trace, 1):
            assessment = escape(trace.assessment.replace("-", " ").capitalize())
            yield (
                f'<li id="trace-{position}"><strong>{assessment}</strong> '
                f"{_literal(trace.location, redactor)}. {_literal(trace.detail, redactor)} "
                f'<a href="#stage-audit-pdf">PDF audit</a></li>'
            )
        yield "</ul>"
    yield "</section>"


def _checklist(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="checklist" aria-labelledby="checklist-heading">'
    yield '<h2 id="checklist-heading">Human checklist</h2>'
    if not review.items:
        yield "<p>No questions were recorded.</p>"
    if review.readiness.state != "ready" and review.items:
        yield "<p>Investigate these observations before starting a detached review.</p>"
    groups = {group.question.id: group.observations for group in review.groups}
    roles = {
        "source": "Source document",
        "candidate": "Guarded candidate document",
        "pdf": "Candidate PDF",
    }
    for role, name in roles.items():
        questions = tuple(question for question in review.items if question.artifact == role)
        if not questions:
            continue
        yield f'<h3 id="{role}-checks">{name}</h3>'
        yield "<ul>"
        for question in questions:
            yield (
                f'<li id="{escape(question.id, quote=True)}">{_literal(question.text, redactor)}'
                f"<br><small><code>{escape(question.id)}</code></small>"
            )
            if question.key.startswith("trace."):
                position = question.key.removeprefix("trace.")
                yield f' <a href="{_fragment(f"trace-{position}")}">Semantic trace</a>'
            if observations := groups.get(question.id):
                yield "<ul>"
                for position, text in observations:
                    yield (
                        f'<li data-position="{position}">Position {position}. '
                        f"{_literal(text, redactor)}</li>"
                    )
                yield "</ul>"
            yield "</li>"
        yield "</ul>"
    yield "</section>"


def _artifacts(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="artifacts" aria-labelledby="artifacts-heading">'
    yield '<h2 id="artifacts-heading">Artifacts</h2>'
    yield "<p>The source is a reference. Open retained documents as untrusted inputs.</p>"
    yield "<ul>"
    for entry in review.artifacts:
        label = _ARTIFACT_LABELS.get(entry.role)
        if label is None:
            continue
        if entry.index is not None:
            label = f"{label} for page {entry.index}"
        url = "/".join(quote(part, safe="") for part in entry.name.split("/"))
        yield (
            f'<li><a href="{escape(url, quote=True)}">{label} · '
            f"{_literal(entry.name, redactor)}</a></li>"
        )
    yield "</ul>"
    yield "</section>"


def _stages(review: RunReview, redactor: Redactor) -> Iterator[str]:
    yield '<section id="stages" aria-labelledby="stages-heading">'
    yield '<h2 id="stages-heading">Run stages</h2>'
    yield (
        "<table><caption>Stage completion and gate decisions</caption><thead><tr>"
        '<th scope="col">Stage</th><th scope="col">Completion</th>'
        '<th scope="col">Gate</th><th scope="col">Recorded detail</th></tr></thead><tbody>'
    )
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
            f'<tr id="{stage.anchor}"><th scope="row">{stage.name.label}<br>'
            f"<small><code>{stage.name.value}</code></small></th><td>{stage.completion}</td>"
            f"<td>{stage.gate}</td><td>{detail}</td></tr>"
        )
    yield "</tbody></table>"
    if review.remediation and review.remediation.edits:
        yield "<details><summary>Remediation outcomes</summary><ul>"
        for edit in review.remediation.edits:
            target = f" at {_literal(edit.target, redactor)}" if edit.target else ""
            yield f"<li>{_literal(edit.kind_id, redactor)}{target} · {edit.label}</li>"
        yield "</ul></details>"
    yield "</section>"
