# SPDX-License-Identifier: AGPL-3.0-only
"""One strict plan codec derives parsing, templates and schema from registered answers."""

import json
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import cast, get_type_hints
lazy from collections.abc import Callable, Iterable, Mapping

import tomli_w

from odfa11y.capture import capture_source
from odfa11y.contracts import decode, fields_of, record_dict, schema_for
from odfa11y.decisions import DecisionScope
from odfa11y.errors import DocumentRefusal, IoFailure, PackageError, PlanError
from odfa11y.evidence.redact import Redactor
from odfa11y.plans.contracts import decision_contract, file_contract, from_file
from odfa11y.plans.model import PLAN_SCHEMA_VERSION, Plan, PlanHeader
from odfa11y.targets import (
    Fingerprint,
    TargetPath,
    require_target,
)
lazy from odfa11y.contracts import JsonObject
lazy from odfa11y.decisions import DecisionKind, OpenDecision
lazy from odfa11y.decisions.decision import QuestionContext
lazy from odfa11y.odf import OdfDocument
lazy from odfa11y.report import Finding

MAX_PLAN_BYTES = 8 * 1024 * 1024


def parse_plan(
    path: str | Path,
    kinds: Mapping[str, DecisionKind],
    *,
    document: OdfDocument | None = None,
    source_sha256: str | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> Plan:
    """Read one source-bound TOML plan, with no accepted legacy tables.

    Returns
    -------
    Plan
        Validated answers and fidelity policy.

    Raises
    ------
    PlanError
        The file is unreadable, malformed or violates a registered contract.

    """
    try:
        with capture_source(Path(path), limit=MAX_PLAN_BYTES, checkpoint=checkpoint) as captured:
            values = tomllib.loads(captured.path.read_text(encoding="utf-8"))
    except PackageError as error:
        raise PlanError(error.message) from error
    except OSError as error:
        raise IoFailure.from_oserror(error) from error
    except (UnicodeError, tomllib.TOMLDecodeError, RecursionError) as exc:
        msg = f"Cannot read plan: {exc}"
        raise PlanError(msg) from exc
    if checkpoint is not None:
        checkpoint()
    return parse_tables(values, kinds, document=document, source_sha256=source_sha256)


def parse_tables(
    values: Mapping[str, object],
    kinds: Mapping[str, DecisionKind],
    *,
    document: OdfDocument | None = None,
    source_sha256: str | None = None,
) -> Plan:
    """Validate the plan's binding and answer tables against declared kinds.

    Returns
    -------
    Plan
        A bound plan, without executing any operation.

    Raises
    ------
    PlanError
        A table, decision kind, target or answer is invalid.

    """
    header = values.get("plan")
    if isinstance(header, Mapping) and (
        "format" in header
        or ("schema_version" in header and header["schema_version"] != PLAN_SCHEMA_VERSION)
    ):
        message = f"Unsupported plan version. Generate a fresh version {PLAN_SCHEMA_VERSION} plan."
        raise PlanError(message)
    contract = file_contract(kinds)
    try:
        record = decode(contract, values, label="plan", error=PlanError)
        return from_file(record, kinds)
    except PlanError as error:
        problems = list(error.problems or (error.message,))
        if document is not None:
            problems.extend(_raw_binding_problems(values, kinds, document))
        header = values.get("plan")
        binding = header.get("source") if isinstance(header, Mapping) else None
        if (
            source_sha256 is not None
            and isinstance(binding, Mapping)
            and isinstance(binding.get("sha256"), str)
            and binding["sha256"] != source_sha256
        ):
            problems.append(
                "Plan/source digest mismatch. Generate a fresh plan and review its answers."
            )
        message = "Plan contains invalid answers or source bindings"
        raise PlanError(message, problems=tuple(dict.fromkeys(problems))) from error


def _raw_binding_problems(
    values: Mapping[str, object], kinds: Mapping[str, DecisionKind], document: OdfDocument
) -> list[str]:
    """Inspect only independently well-formed identities after answer decoding failed."""
    problems = []
    tables = values.get("decisions")
    if not isinstance(tables, Mapping):
        return problems
    for kind_id, entries in tables.items():
        kind = kinds.get(kind_id)
        if kind is None or kind.domain is None or not isinstance(entries, Mapping):
            continue
        for path, fields in entries.items():
            if not isinstance(fields, Mapping) or not (
                fields.keys() - {"fingerprint", "unanswered", "declined"}
            ):
                continue
            try:
                target_path = TargetPath(path)
                expected = Fingerprint(fields.get("fingerprint"))
            except PlanError:
                continue  # The contract decoder already reports malformed identities.
            try:
                current = kind.domain.binding(document, target_path)
                if current.fingerprint != expected:
                    problems.append(f"{kind.id} @ {path}: fingerprint mismatch")
            except (PlanError, DocumentRefusal) as error:
                problems.append(f"{kind.id} @ {path}: {error.message}")
    return problems


def render_plan(
    header: PlanHeader,
    decisions: Iterable[OpenDecision],
    *,
    findings: Iterable[Finding] = (),
    optional: Iterable[OpenDecision] = (),
) -> str:
    """Print the binding header and disabled, reviewable answers with shared field help.

    Returns
    -------
    str
        TOML with active binding metadata and inert question blocks.

    """
    lines = [
        "# To answer a question, replace its unanswered line with reviewed field values.",
        "[plan]",
        f"schema_version = {PLAN_SCHEMA_VERSION}",
        f"generator = {json.dumps(header.generator)}",
        f"source.sha256 = {json.dumps(header.source.sha256)}",
        "",
    ]
    by_rule = defaultdict(list)
    by_target = defaultdict(list)
    for finding in findings:
        by_rule[finding.rule].append(finding)
        if finding.location is not None:
            by_target[finding.rule, finding.location.path].append(finding)
    redactor = Redactor(())
    decisions = tuple(decisions)
    if any(not question.rules for question in decisions):
        message = "Questions without raised findings belong in the optional overrides section"
        raise PlanError(message)
    for index, decision in enumerate((*decisions, *optional)):
        if index == len(decisions):
            lines += ["# Optional overrides (no finding raised)", ""]
        kind = decision.kind
        key = "decisions." + json.dumps(kind.id)
        if decision.target is not None:
            key += "." + json.dumps(decision.target.path)
        lines.extend(_finding_comments(decision, by_rule, by_target, redactor))
        if decision.context is not None:
            lines.append(_context_comment(decision.context, redactor))
        lines += [f"[{key}]"]
        if decision.current:
            lines.append(
                "# Current: "
                + json.dumps(
                    redactor.record(record_dict(dict(decision.current))), ensure_ascii=True
                )
            )
        if decision.target is not None:
            lines.append(f"fingerprint = {json.dumps(require_target(decision.target).fingerprint)}")
        lines.append("unanswered = true")
        lines.extend(_answer_help(kind))
        lines.append("")
    return _check_rendered_size("\n".join(lines))


def render_reviewed_plan(plan: Plan) -> str:
    """Render current-format reviewed answers in canonical TOML."""
    return _check_rendered_size(tomli_w.dumps(_compact(plan.as_dict())))


def _compact(values: JsonObject) -> JsonObject:
    return {
        key: _compact(value) if isinstance(value, dict) else value
        for key, value in sorted(values.items())
        if value is not None
    }


def _check_rendered_size(text: str) -> str:
    if len(text.encode("utf-8")) > MAX_PLAN_BYTES:
        message = f"Generated plan exceeds the {MAX_PLAN_BYTES}-byte limit."
        raise PlanError(message)
    return text


def _answer_help(kind: DecisionKind) -> list[str]:
    lines = []
    hints = get_type_hints(kind.answer_type, include_extras=True)
    for field in fields_of(kind.answer_type):
        schema = schema_for(hints[field.name], input=True)
        help_text = schema.get("description", field.name)
        lines.append(f"# Field {field.name} ({_constraint_prose(schema)}). {help_text}")
    return lines


def _finding_comments(decision: OpenDecision, by_rule, by_target, redactor: Redactor) -> list[str]:
    lines: list[str] = []
    for rule in decision.rules:
        related = (
            by_rule.get(rule, ())
            if decision.target is None
            else by_target.get((rule, decision.target.path), ())
        )
        if related:
            for finding in related:
                lines.append(
                    f"# {rule.id} {finding.severity.value}: "
                    + json.dumps(redactor.text(finding.message), ensure_ascii=True)
                )
                if finding.details:
                    lines.append(
                        "# Detail: "
                        + json.dumps(redactor.record(dict(finding.details)), ensure_ascii=True)
                    )
        else:
            lines.append(f"# {rule.id} {rule.severity.value}: {rule.title}")
    return lines


def _context_comment(context: QuestionContext, redactor: Redactor) -> str:
    parts = [context.element_kind]
    for value in (context.name, context.excerpt):
        if value:
            parts.append(json.dumps(redactor.text(value)[:60], ensure_ascii=True))
    for label, value in (
        ("page", context.page),
        ("sheet", context.sheet),
        ("slide", context.slide),
    ):
        if value:
            parts.append(label + " " + json.dumps(redactor.text(value)[:60], ensure_ascii=True))
    return "# " + ", ".join(parts)


def answer_schema(answer_type: type[object]) -> JsonObject:
    """Derive the sparse input schema from answer fields, defaults and constraints.

    Returns
    -------
    JsonObject
        Strict answer properties, with cross-field requirements from the answer class.

    """
    return schema_for(answer_type, input=True)


def plan_schema(kinds: Mapping[str, DecisionKind]) -> JsonObject:
    """Describe the plan file using its generated, annotated table contract."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:odfa11y:schema:plan-file",
        **schema_for(file_contract(kinds), input=True),
    }


def decision_schema(kinds: Mapping[str, DecisionKind], *, open_decision: bool) -> JsonObject:
    """Describe kind-dependent decision projections from their annotations."""
    return schema_for(decision_contract(kinds, open_decision=open_decision))


def decision_reference(kinds: Mapping[str, DecisionKind]) -> str:
    """Describe registered answers from the same schema used by the parser.

    Returns
    -------
    str
        A Markdown reference fragment with authoritative answer fields and constraints.

    """
    lines = ["## Registered decisions", ""]
    for kind in kinds.values():
        lines += [f"### `{kind.id}`", "", f"Scope: {kind.scope.value}.", ""]
        if kind.scope == DecisionScope.TARGET:
            lines += ["Use the audit's canonical target and mandatory fingerprint.", ""]
        schema = answer_schema(kind.answer_type)
        required = cast("list[str]", schema.get("required", []))
        lines += ["| Field | Required | Value constraints | Help |", "| --- | --- | --- | --- |"]
        properties = cast("dict[str, JsonObject]", schema["properties"])
        for name, field_schema in properties.items():
            value = _constraint_prose(field_schema)
            help_text = str(field_schema.get("description", "")).replace("|", "\\|")
            lines.append(
                f"| `{name}` | {'yes' if name in required else 'no'} | {value} | {help_text} |"
            )
        if alternatives := schema.get("anyOf"):
            choices = cast("list[JsonObject]", alternatives)
            names = dict.fromkeys(
                name for choice in choices for name in cast("list[str]", choice["required"])
            )
            lines += [
                "",
                "Supply at least one of: " + ", ".join(f"`{name}`" for name in names) + ".",
            ]
        lines.append("")

    return "\n".join(lines)


def _constraint_prose(schema: JsonObject) -> str:
    """Describe the answer schema in the plan field tables."""
    if alternatives := schema.get("anyOf"):
        choices = cast("list[JsonObject]", alternatives)
        return " or ".join(
            _constraint_prose(choice) for choice in choices if choice.get("type") != "null"
        )
    if values := schema.get("enum"):
        return "One of " + ", ".join(f"`{value}`" for value in cast("list[object]", values))
    kind = schema.get("type")
    if kind == "array":
        item = cast("JsonObject", schema["items"])
        minimum = schema.get("minItems", 0)
        return f"List of {_constraint_prose(item)}; at least {minimum} items."
    parts = [str(kind)]
    if format_name := schema.get("format"):
        parts.append(str(format_name).removeprefix("odfa11y-").replace("-", " "))
    if schema.get("pattern") == r"\S":
        parts.append("nonblank")
    for key, phrase in (("minimum", "at least"), ("maximum", "at most")):
        if key in schema:
            parts.append(f"{phrase} {schema[key]}")
    return "; ".join(parts)
