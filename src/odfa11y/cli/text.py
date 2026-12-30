# SPDX-License-Identifier: AGPL-3.0-only
"""Render typed facts for people and escape untrusted terminal fields."""

import shutil
from collections.abc import Iterable
from dataclasses import fields, is_dataclass

from wcwidth import wcswidth, wrap

import odfa11y as api
from odfa11y import OutcomeKind, Report

from .exit_codes import command_exit

BYTE_MAX = 0xFF
SURROGATES = range(0xD800, 0xE000)
BIDI_CONTROLS = frozenset({0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)})

UNSAFE_CONTROLS = frozenset({*range(0x20), *range(0x7F, 0xA0), *BIDI_CONTROLS, 0x2028, 0x2029})


def terminal_text(value: object) -> str:
    """Escape terminal and direction controls while preserving ordinary Unicode.

    Returns
    -------
    str
        One safe field, with control characters represented by visible escapes.

    """
    result = []
    for character in str(value):
        code = ord(character)
        if code in UNSAFE_CONTROLS or code in SURROGATES:
            result.append(f"\\x{code:02x}" if code <= BYTE_MAX else f"\\u{code:04x}")
        else:
            result.append(character)
    return "".join(result)


def _render_text(
    report: Report,
    *,
    severities,
    rules,
    limit,
    group,
    details: bool,
) -> str:
    lines = [
        *_field("Subject: ", f"{report.subject} ({report.kind})"),
        (
            f"Findings: {report.error_count} error(s), "
            f"{report.warning_count} warning(s), {report.info_count} info"
        ),
    ]
    findings = [
        item
        for item in report.findings
        if (not severities or item.severity.value in severities)
        and (not rules or item.rule_id in rules)
    ]
    if group:
        findings.sort(
            key=lambda item: getattr(item, "severity" if group == "severity" else "rule_id")
        )
    if len(findings[:limit]) != len(report.findings):
        lines.append(f"Showing {len(findings[:limit])} of {len(report.findings)} findings.")
    if findings:
        for finding in findings[:limit]:
            lines.extend(
                _field(f"  {finding.severity.value.upper()} {finding.rule_id}: ", finding.message)
            )
            if finding.location:
                lines.extend(_field("    location: ", finding.location.label))
            for key, value in finding.details.items() if details else ():
                lines.extend(_field(f"    {terminal_text(key)}: ", value))
    lines.extend(_decisions(report, details=details))
    if details and report.facts:
        lines.append("Facts:")
        lines.extend(_fact_lines(report))
    return "\n".join(lines)


def _decisions(report: Report, *, details: bool) -> list[str]:
    lines = []
    if report.decisions:
        lines.append("Open decisions:")
        for decision in report.decisions:
            target = decision.target.path if decision.target else "document"
            lines.extend(_field(f"  {decision.kind.id}: ", target))
            if details and decision.context is not None:
                context = "; ".join(
                    f"{item.name}={getattr(decision.context, item.name)}"
                    for item in fields(decision.context)
                    if getattr(decision.context, item.name) is not None
                )
                lines.extend(_field("    Context: ", context))
    return lines


def _fact_lines(report: Report) -> list[str]:
    lines = []
    for record in report.facts:
        if not is_dataclass(record) or isinstance(record, type):
            message = "Report facts must be dataclass values"
            raise TypeError(message)
        producer = getattr(record, "producer", type(record).__name__)
        for item in fields(record):
            if item.name.startswith("_") or item.name == "producer":
                continue
            value = getattr(record, item.name)
            lines.extend(_field(f"  {producer}.{item.name}: ", _summarize(value)))
    return lines


def _field(label: str, value: object) -> list[str]:
    return [(terminal_text(label) + terminal_text(value)).rstrip()]


def display_text(text: str, width: int | None = None, *, encoding: str | None = None) -> str:
    """Lay out a whole human response in display cells, splitting overlong tokens."""
    columns = width or min(240, max(30, shutil.get_terminal_size((80, 24)).columns))
    if encoding:
        text = text.encode(encoding, "backslashreplace").decode(encoding)
    lines = []
    for line in text.split("\n"):
        if wcswidth(line) <= columns:
            lines.append(line)
        else:
            indent = line[: len(line) - len(line.lstrip(" "))][: columns // 3]
            lines.extend(
                wrap(
                    line.lstrip(" "),
                    width=columns,
                    line_break="ascii",
                    initial_indent=indent,
                    subsequent_indent=indent,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
            )
    return "\n".join(lines)


def _summarize(value: object) -> str:
    if value is None:
        return "unmeasured"
    if isinstance(value, (tuple, list, dict)):
        return f"{len(value)} record(s)"
    if is_dataclass(value):
        return ", ".join(
            f"{item.name}={_summarize(getattr(value, item.name))}"
            for item in fields(value)
            if not item.name.startswith("_")
        )
    return str(value)


def render_reports(
    reports: Iterable[Report],
    *,
    severities=None,
    rules=None,
    limit: int | None = None,
    group: str | None = None,
    details: bool = True,
) -> str:
    return "\n\n".join(
        _render_text(
            report,
            severities=severities,
            rules=rules,
            limit=limit,
            group=group,
            details=details,
        )
        for report in reports
    )


def inspection_verdict(status: OutcomeKind, *, comparison: bool) -> str:
    if comparison:
        headline = {
            OutcomeKind.PASSED: "Fidelity comparison passed.",
            OutcomeKind.STRICT_WARNINGS: "Strict fidelity comparison found warnings.",
            OutcomeKind.ERRORS: "Fidelity comparison found errors.",
            OutcomeKind.EXECUTION_FAILURE: "Fidelity comparison could not complete.",
            OutcomeKind.USAGE_ERROR: "Fidelity comparison was refused.",
        }[status]
    else:
        headline = {
            OutcomeKind.PASSED: "Audit completed without findings that fail the selected gate.",
            OutcomeKind.STRICT_WARNINGS: "Strict audit found warnings.",
            OutcomeKind.ERRORS: "Audit found errors or refused input.",
            OutcomeKind.EXECUTION_FAILURE: "One or more requested audits could not complete.",
            OutcomeKind.USAGE_ERROR: "One or more requested audits were refused.",
        }[status]
    return f"{headline.removesuffix('.')} (exit {command_exit(status)})."


def remedy_hint(remedy: api.Remedy) -> str:
    target = terminal_text(remedy.target or "the document")
    detail = terminal_text(remedy.detail or "the declared resource")
    match remedy.action:
        case api.RemedyAction.REGENERATE_PLAN:
            return "Next: generate a fresh plan for this source and review its answers."
        case api.RemedyAction.REBIND_PLAN:
            return "Next: create a fresh plan with a named output and review its answers."
        case api.RemedyAction.CHOOSE_OUTPUT:
            return "Next: choose an available destination or explicitly replace a regular file."
        case api.RemedyAction.VERIFY_OUTPUT | api.RemedyAction.RESUME_BATCH:
            return "Next: " + remedy.action.meaning
        case api.RemedyAction.INSTALL_TOOL:
            return f"Next: install or select {target}."
        case api.RemedyAction.EMBED_RESOURCE:
            return f"Next: embed {detail} for {target} in the source application."
        case api.RemedyAction.EDIT_IN_APPLICATION:
            instruction = terminal_text(remedy.detail or "")
            return f"Next: edit {target} in the source application. {instruction}".rstrip()

    message = "Unhandled remedy action"
    raise ValueError(message)


def _recovery_lines(problems: Iterable[str], remedy: api.Remedy | None) -> list[str]:
    lines = [line for problem in problems for line in _field("  - ", problem)]
    if remedy is not None:
        lines.append("  " + remedy_hint(remedy))
    return lines


def audit_next_step(result: api.AuditResult) -> str | None:
    for item in result.inputs:
        if item.plannable and any(report.decisions for report in item.reports):
            return (
                "Next: create a plan with a named output and review its questions.\n"
                f"Plan source: {terminal_text(item.source)}"
            )
    return None


def render_remediation(result: api.RemediationResult, *, preview: bool) -> str:
    lines = ["Preview. Nothing written."] if preview else []
    for outcome in result.outcomes:
        target = f" [{terminal_text(outcome.target)}]" if outcome.target else ""
        proposed = preview and outcome.status.value == "applied"
        status = "proposed" if proposed else outcome.status.value
        detail = f"In-memory trial: {outcome.message}" if proposed else outcome.message
        lines += _field(f"- {status} {outcome.kind_id}{target}: ", detail)
        if outcome.failure and outcome.failure.remedy:
            lines.append(remedy_hint(outcome.failure.remedy))
    for prediction in result.predictions:
        resolved = ", ".join(finding.rule_id for finding in prediction.resolved) or "none"
        remaining = ", ".join(finding.rule_id for finding in prediction.remaining) or "none"
        lines += _field(
            f"Prediction {prediction.kind_id}: ", f"resolved {resolved}; remaining {remaining}"
        )
    for question in result.unanswered:
        target = f" at {question.target}" if question.target else ""
        lines += _field(
            f"Unanswered {question.kind_id}{target}: ", question.reason or "No answer supplied"
        )
    lines += [
        terminal_text(f"- {violation.kind}: {violation.message}") for violation in result.violations
    ]
    schema = result.schema
    lines.append(
        f"Schema: {schema.status}; ODF {schema.version}; {schema.before_count} before, "
        f"{schema.after_count} after, {schema.new_count} new"
    )
    match result.publication:
        case api.PublicationState.PUBLISHED:
            lines += _field("Wrote: ", result.destination)
        case api.PublicationState.REFUSED:
            lines.append("Not published; review the failed guards.")
    if result.output_failure:
        lines += _field("Output: ", result.output_failure.message)
    lines.append(f"Remediation exit {command_exit(result.outcome_kind)}.")
    return "\n".join(lines)


def _stage_detail(stage: api.StageResult) -> str:
    match stage.outcome:
        case api.Refused(error=error) | api.Crashed(error=error):
            return error.message
        case api.Skipped(reason=reason, stage=producer):
            return reason.value + (f": {producer.value}" if producer else "")
        case api.NotApplicable(reason=reason):
            return reason
    if stage.report:
        return (
            f"Errors recorded: {stage.report.error_count}. "
            f"Warnings recorded: {stage.report.warning_count}."
        )
    if stage.remediation:
        result = stage.remediation
        return f"{len(result.outcomes)} edit outcomes; schema {result.schema.status}"
    return ""


def _stage_lines(stages: Iterable[api.StageResult], *, indent: str = "") -> list[str]:
    lines = []
    for stage in stages:
        status = stage.outcome.status
        if stage.name is api.Stage.AUDIT_SOURCE and isinstance(stage.outcome, api.Passed):
            status = "observed"
        lines += _field(f"{indent}- {stage.name.value}: {status}; ", _stage_detail(stage))
        if isinstance(stage.outcome, api.Refused | api.Crashed):
            error = stage.outcome.error
            lines += [indent + line for line in _recovery_lines(error.problems, error.remedy)]
    return lines


def render_run(
    record: api.RunRecord,
    directory,
    *,
    output_failure: api.RunOutputFailure | api.RunInterrupted | None = None,
) -> str:
    status = (
        f"{record.failed_stage.label} failed."
        if record.failed_stage
        else "The selected run stages completed."
    )
    lines = [status, *_field("Evidence saved at ", directory), f"Profile: {record.profile.value}"]
    lines += _stage_lines(record.stages)
    lines += _field("Review: ", str(directory) + "/REVIEW.html")
    result = record.outcome_kind
    if output_failure is not None:
        lines.append(
            f"Primary evidence: sealed (exit {command_exit(output_failure.evidence_outcome)})."
        )
        result = output_failure.outcome_kind
    lines.append(
        f"Run exit {command_exit(result)}. Use evidence verify to inspect distribution readiness."
    )
    return "\n".join(lines)


def render_batch(record: api.BatchRecord, directory) -> str:
    lines = [f"Profile: {record.profile.value}"]
    for item in record.items:
        facts = [item.status]
        if item.outcome_kind is not None:
            facts.append(f"exit {command_exit(item.outcome_kind)}")
        if item.failed_stage is not None:
            facts.append(f"stage {item.failed_stage}")
        facts.append(f"evidence {item.evidence}" if item.evidence else "no evidence recorded")
        lines += _field(f"- {item.id}: ", ", ".join(facts))
        if item.error:
            lines += _field("  Reason: ", item.error.message)
            lines += _recovery_lines(item.error.problems, item.error.remedy)
        lines += _stage_lines(item.stages, indent="  ")
    if record.failure:
        lines += _field("Batch stopped: ", record.failure.message)
    if record.summary_failure:
        lines += _field("Summary publication: ", record.summary_failure.message)
    if record.remaining_ids:
        lines += _field("Remaining: ", ", ".join(record.remaining_ids))
    if record.recovery:
        lines.append(remedy_hint(record.recovery))
    lines += _field("Evidence: ", directory)
    lines.append(f"Batch {record.status} (exit {command_exit(record.outcome_kind)}).")
    return "\n".join(lines)


def render_doctor(info: api.DoctorResult) -> str:
    lines = [f"odfa11y: {info.odfa11y}; Python: {info.python}", f"Platform: {info.platform}"]
    lines += [f"{name}: {version}" for name, version in info.libraries.items()]
    for tool in (info.toolchain.libreoffice, info.toolchain.verapdf):
        if tool:
            lines.append(f"{tool.name}: {tool.version}")
    for unavailable in info.unavailable:
        lines += _field(f"{unavailable.tool} unavailable: ", "; ".join(unavailable.blocks))
        lines.append(f"Select with --{unavailable.selection} PATH.")
    for result in info.capabilities:
        lines += _field(f"{result.id.value}: {result.status.value}; ", result.meaning)
        lines += _field("  Related rules: ", ", ".join(result.related_rules))
        if result.reason:
            lines += _field("  Reason: ", result.reason)
    lines.append(f"Environment probe exit {command_exit(info.outcome_kind)}.")
    lines.append("Scope: dependency identities and scoped experiments; no conformance verdict.")
    return "\n".join(lines)
