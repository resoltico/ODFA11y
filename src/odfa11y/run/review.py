# SPDX-License-Identifier: AGPL-3.0-only
"""Put outstanding human work before gates and source-to-candidate facts."""

import json
from html import escape

from odfa11y.contracts import JsonValue, record_dict
from odfa11y.plans import SamePagination
from odfa11y.progress import Stage
from odfa11y.status import Crashed, GateFailed, NotApplicable, Passed, Refused, Skipped
lazy from odfa11y.evidence.redact import Redactor
lazy from odfa11y.run.questions import ReviewGroup
lazy from odfa11y.run.record import RunRecord, StageResult
lazy from odfa11y.run.remediation import RemediationObservation

NOT_VALIDATION = (
    "veraPDF did not run: the built-in PDF checks are a smoke test, not PDF/UA validation."
)


def render_review(
    record: RunRecord,
    *,
    redactor: Redactor | None = None,
    images: tuple[str, ...] = (),
    groups: list[ReviewGroup] | None = None,
    remediation: RemediationObservation | None = None,
) -> str:
    """Render outstanding decisions, observed review topics and facts without duplicate audits."""
    title = f"Review sheet for {_literal(record.source_name, redactor)}"
    lines = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{title}</title>",
        "</head><body><main>",
        f"<h1>{title}</h1>",
        "<h2>Needs a human</h2>",
        "<ul>",
    ]
    lines += _attention(record, redactor, remediation) or [
        "<li>No failed stage, error/warning finding or unanswered decision.</li>"
    ]
    lines += ["</ul>", "<h2>Human review still required</h2>"]
    if record.human_review:
        lines += _questions(record, groups or [], redactor)
    if any(
        stage.name == Stage.EXPORT_REMEDIATED and isinstance(stage.outcome, Passed)
        for stage in record.stages
    ):
        lines += [
            "<h3>Exported PDF candidate</h3>",
            '<p>Open the <a href="remediated.pdf">candidate PDF</a> in the reader you use.',
            "Check reading order, alternative text, links and table navigation where present.",
            "Record the reader, assistive technology and observed results in the detached review.",
            "</p>",
        ]
    if record.semantic_trace:
        lines += ["<h3>Semantic changes in the PDF</h3>", "<ul>"]
        for trace in record.semantic_trace:
            decision = ", ".join(
                f"{answer.kind_id} at {answer.target}" for answer in trace.reviewed
            )
            suffix = f" Reviewed answers: {_literal(decision, redactor)}." if decision else ""
            lines.append(
                f"<li>{trace.state} ({trace.assessment}): {_literal(trace.location, redactor)}. "
                f"{_literal(trace.detail, redactor)}{suffix}</li>"
            )
        lines.append("</ul>")
    validator = next((stage for stage in record.stages if stage.name == Stage.VALIDATE_PDF), None)
    if validator is None or not isinstance(validator.outcome, Passed):
        caveat = (
            "veraPDF did not pass: PDF/UA conformance was not established."
            if validator and isinstance(validator.outcome, GateFailed | Refused | Crashed)
            else NOT_VALIDATION
        )
        lines.append(f"<p>{escape(caveat)}</p>")
    failed_at = f" (failed at {record.failed_stage})" if record.failed_stage else ""
    lines += [
        "<h2>Gates</h2>",
        f"<p>Assurance profile {record.profile.value}</p>",
        f"<p>Automated gates: <strong>{record.status.upper()}</strong>{failed_at}</p>",
        "<table><caption>Run stage outcomes</caption>",
        '<thead><tr><th scope="col">Stage</th><th scope="col">Status</th>'
        '<th scope="col">Detail</th></tr></thead><tbody>',
    ]
    for stage in record.stages:
        detail = _literal(_detail(stage, remediation), redactor)
        lines.append(
            f'<tr><th scope="row">{stage.name}</th>'
            f"<td>{stage.outcome.status}</td><td>{detail}</td></tr>"
        )
    if images:
        lines += ["</tbody></table>", "<h2>Rendered page differences</h2>", "<ul>"]
        lines += _differences(record, images)
        lines += ["</ul>"]
    else:
        lines.append("</tbody></table>")
    if remediation is not None and remediation.edits:
        lines += ["<h2>Remediation outcomes</h2>", "<ul>"]
        for edit in remediation.edits:
            target = f" at {_literal(edit.target, redactor)}" if edit.target else ""
            lines.append(f"<li>{_literal(edit.kind_id, redactor)}{target}: {edit.label}</li>")
        lines.append("</ul>")
    lines += [
        "<h2>Machine-established facts</h2>",
        "<ul>",
        *_facts(record, redactor),
        "</ul>",
        "</main></body></html>",
    ]
    return "\n".join(lines) + "\n"


def _questions(
    record: RunRecord, groups: list[ReviewGroup], redactor: Redactor | None
) -> list[str]:
    grouped = {group.question.id: group.observations for group in groups}
    lines = ['<ul id="review-questions">']
    for item in record.human_review:
        instruction = f"<li><strong>{_literal(item.id)}</strong> {_literal(item.text, redactor)}"
        observations = grouped.get(item.id)
        if observations is None:
            lines.append(instruction + "</li>")
            continue
        lines.extend((
            instruction,
            f"<details><summary>Show {len(observations)} {item.artifact} observations</summary>",
            "<ol>",
        ))
        for index, text in observations:
            lines.append(f'<li value="{index}">Position {index}. {_literal(text, redactor)}</li>')
        lines.extend(("</ol>", "</details>", "</li>"))
    return [*lines, "</ul>"]


def _detail(stage: StageResult, remediation: RemediationObservation | None) -> str:
    match stage.outcome:
        case Refused(error=error) | Crashed(error=error):
            return str(error)
        case Skipped(reason=reason, stage=producer):
            return f"{reason.value}" + (f": {producer}" if producer else "")
        case NotApplicable(reason=reason):
            return reason
    if stage.report:
        return f"{stage.report.error_count} error(s), {stage.report.warning_count} warning(s)"
    if stage.name is Stage.REMEDIATE and remediation is not None:
        return f"{len(remediation.edits)} outcome(s); schema: {remediation.schema.status}"
    return ""


def _literal(value: object, redactor: Redactor | None = None) -> str:
    """Render one line of redacted plain text as inert HTML content."""
    text = str(value)
    if redactor is not None:
        text = redactor.text(text)
    return escape(" ".join(text.split()))


def _measurements(stage: StageResult | None) -> dict[str, JsonValue]:
    result = {}
    if stage and stage.report:
        for facts in stage.report.facts:
            values = record_dict(facts)
            producer = values.pop("producer")
            result.update({f"{producer}.{key}": value for key, value in values.items()})
    return result


def _facts(record: RunRecord, redactor: Redactor | None) -> list[str]:
    stages = {stage.name: stage for stage in record.stages}
    source = _measurements(stages.get(Stage.AUDIT_SOURCE))
    candidate = _measurements(stages.get(Stage.AUDIT_REMEDIATED))
    if redactor:
        source = redactor.record(source)
        candidate = redactor.record(candidate)
    facts = [
        f"<li>{_literal(key)}: source {_literal(_value(source.get(key)))}. Candidate "
        f"{_literal(_value(candidate.get(key)))}</li>"
        for key in sorted(source.keys() | candidate.keys())
    ]
    for name in (Stage.AUDIT_PDF, Stage.VALIDATE_PDF, Stage.FIDELITY):
        measurements = _measurements(stages.get(name))
        if redactor:
            measurements = redactor.record(measurements)
        facts += [
            f"<li>{name} {_literal(key)}: {_literal(_value(value))}</li>"
            for key, value in measurements.items()
        ]
    return facts or ["<li>No stage produced facts.</li>"]


def _value(value: JsonValue) -> str:
    return "unmeasured" if value is None else json.dumps(value, ensure_ascii=False)


def _attention(
    record: RunRecord, redactor: Redactor | None, remediation: RemediationObservation | None
) -> list[str]:
    lines = []
    candidate_exists = any(
        stage.name == Stage.AUDIT_REMEDIATED and stage.report for stage in record.stages
    )
    for stage in record.stages:
        if isinstance(stage.outcome, Refused | Crashed):
            detail = _literal(str(stage.outcome.error), redactor)
            lines.append(f"<li>{stage.name}: {detail}</li>")
        if stage.report and (stage.name != Stage.AUDIT_SOURCE or not candidate_exists):
            for index, finding in enumerate(stage.report.findings, 1):
                if finding.severity.value not in {"error", "warning"}:
                    continue
                context = (
                    f" at {_literal(finding.location.label, redactor)}" if finding.location else ""
                )
                lines.append(
                    f"<li>{stage.name}.{index}.{finding.rule_id}{context}. "
                    f"{finding.severity.value}: {_literal(finding.message, redactor)}</li>"
                )
    if remediation is not None:
        lines += [
            f"<li>{'Declined' if item.declined else 'Unanswered'}: "
            f"{_literal(item.kind_id, redactor)}"
            + (f" at {_literal(item.target, redactor)}" if item.target else "")
            + "</li>"
            for item in remediation.unanswered
        ]
    return lines


def _differences(record: RunRecord, images: tuple[str, ...]) -> list[str]:
    fidelity = next((stage.report for stage in record.stages if stage.name == Stage.FIDELITY), None)
    if fidelity is None:
        return []
    links = set(images)
    policy = record.fidelity_policy
    threshold = (
        f" Threshold {policy.raster_tolerance}." if isinstance(policy, SamePagination) else ""
    )
    result = []
    for finding in fidelity.findings:
        name = finding.details.get("diff_image")
        if not isinstance(name, str) or name not in links:
            continue
        page = _literal(finding.details.get("page"))
        ratio = _literal(finding.details.get("changed_ratio"))
        result.append(
            f'<li><a href="diff/{escape(name)}">Page {page} difference image</a>'
            f" — changed-pixel ratio {ratio}.{threshold}</li>"
        )
    return result
