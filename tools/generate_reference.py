# SPDX-License-Identifier: AGPL-3.0-only
"""Generate published reference artifacts from their typed authorities."""

import argparse
import json
from pathlib import Path
from typing import cast

from odfa11y.cli.exit_codes import command_exit
from odfa11y.cli.parser import CLI_CONTRACT, build_parser
from odfa11y.cli.transport import CAPABILITIES, SCHEMA_VERSION
from odfa11y.concepts.review import ReviewTopic
from odfa11y.contracts import JsonObject
from odfa11y.decisions import DecisionScope
from odfa11y.decisions.edit import Status
from odfa11y.errors import RemedyAction
from odfa11y.families import REGISTRY
from odfa11y.families.probes import CapabilityStatus, ProbeId
from odfa11y.families.text.tables.classification import TableKind
from odfa11y.glossary import TERMS
from odfa11y.odf import Family, Layout, Part, Use
from odfa11y.plans.codec import decision_reference
from odfa11y.progress import Stage, Step, StepState
from odfa11y.remediate.catalogue import registered_kinds
from odfa11y.remediate.violations import ViolationKind
from odfa11y.report import (
    RULES,
    ReportKind,
)
from odfa11y.rules.coverage import coverage_map
from odfa11y.rules.registry import Severity
from odfa11y.schemas import generated_schemas, registered_contracts
from odfa11y.status import (
    OUTCOME_PRECEDENCE,
    OutcomeKind,
    SkipReason,
)
from odfa11y.status import Profile as AssuranceProfile

SCHEMA_DIRECTORY = Path(__file__).resolve().parents[1] / "src/odfa11y/schemas"
FORMATS = {contract.name: contract.record for contract in registered_contracts()}


USER_ENUMS = (
    OutcomeKind,
    AssuranceProfile,
    Stage,
    Step,
    StepState,
    ReviewTopic,
    Severity,
    RemedyAction,
    ReportKind,
    SkipReason,
    DecisionScope,
    Family,
    Layout,
    Part,
    Use,
    ProbeId,
    CapabilityStatus,
    TableKind,
    Status,
    ViolationKind,
)


def schemas() -> dict[str, JsonObject]:
    """Derive all versioned JSON format schemas from registered record types.

    Returns
    -------
    dict[str, JsonObject]
        Generated schemas keyed by their public format names.

    """
    records = generated_schemas()
    records["cli"] = _cli_schema(records)
    return records


def _cli_schema(records: dict[str, JsonObject]) -> JsonObject:
    def reference(name):
        return {"$ref": records[name]["$id"]}

    def closed(**fields):
        return {
            "type": "object",
            "properties": fields,
            "required": list(fields),
            "additionalProperties": False,
        }

    def either(*nodes):
        return {"oneOf": list(nodes)}

    primitive = {"type": "string"}
    optional = {"type": ["string", "null"]}
    null = {"type": "null"}
    output = reference("output-receipt")
    failure = {"$ref": f"{records['invocation-failure']['$id']}#/properties/error"}
    result_schemas = {
        "audit": either(
            reference("audit"),
            closed(
                report=either(reference("audit"), null),
                output=output,
                failure=either(failure, null),
            ),
        ),
        "compare": either(
            reference("comparison"),
            closed(
                report=either(reference("comparison"), null),
                output=output,
                failure=either(failure, null),
            ),
        ),
        "plan create": closed(plan=reference("plan"), output=either(output, null)),
        "plan format": output,
        "plan check": reference("plan-check"),
        "plan diff": reference("plan-diff"),
        "remediate": reference("remediation"),
        "export": reference("export"),
        "run": either(
            closed(record=reference("run-result"), evidence_directory=primitive),
            reference("run-interrupted"),
            reference("run-output-failure"),
        ),
        "batch": reference("batch"),
        "batch preview": reference("batch-preview"),
        "batch generate-plans": reference("bulk-plan"),
        "evidence verify": reference("evidence-verification"),
        "evidence prepare-review": output,
        "evidence finalize-review": output,
        "evidence prepare-attachment": output,
        "doctor": reference("doctor"),
        "config show": reference("workflow-settings"),
        "explain": reference("rule-explanation"),
        "example copy": output,
    }
    outcome = {"enum": [kind.value for kind in OutcomeKind]}
    schema_version = {"const": SCHEMA_VERSION}
    results = [
        closed(
            schema_version=schema_version,
            kind={"const": "result"},
            command={"const": command},
            outcome_kind=outcome,
            payload=payload,
        )
        for command, payload in result_schemas.items()
    ]
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:odfa11y:schema:cli",
        "oneOf": [
            *results,
            closed(
                schema_version=schema_version,
                kind={"const": "invocation-error"},
                command=optional,
                outcome_kind=outcome,
                failure=failure,
            ),
            closed(
                schema_version=schema_version,
                kind={"const": "help"},
                command=optional,
                text=primitive,
            ),
            closed(
                schema_version=schema_version,
                kind={"const": "version"},
                version=primitive,
                cli_contract={"const": CLI_CONTRACT},
                capabilities=closed(**{
                    name: {"const": marker} for name, marker in CAPABILITIES.items()
                }),
            ),
        ],
    }


def rule_reference() -> str:
    """Render one catalogue row per authoritative rule.

    Returns
    -------
    str
        The generated Markdown rule reference.

    """
    lines = [
        "# Rule reference",
        "",
        "Rules define each finding's identity, severity, category and possible decision kinds.",
        "Findings reference these rules; open decisions carry the human questions.",
        "The [registry](../src/odfa11y/rules/registry.py) is authoritative.",
        "",
        "## Registered rules",
        "",
        "| ID | Severity | Finding | Decision kinds |",
        "| --- | --- | --- | --- |",
    ]
    for rule in sorted(RULES.values(), key=lambda value: value.id):
        decisions = ", ".join(
            f"`{kind.id}`" for kind in registered_kinds().values() if rule in kind.resolves
        )
        lines.append(
            f"| `{rule.id}` | {rule.severity.value.title()} | {rule.title} | {decisions} |"
        )
    return "\n".join(lines) + "\n\n"


def _actions(parser: argparse.ArgumentParser) -> list[argparse.Action]:
    return parser._actions


def _commands(action: argparse.Action) -> dict[str, argparse.ArgumentParser] | None:
    choices = action.choices
    if (
        isinstance(choices, dict)
        and choices
        and all(isinstance(parser, argparse.ArgumentParser) for parser in choices.values())
    ):
        return cast("dict[str, argparse.ArgumentParser]", choices)
    return None


def _argument_reference(parser: argparse.ArgumentParser) -> list[str]:
    lines = [
        "| Argument | Values | Required | Default / choices | Help |",
        "| --- | --- | --- | --- | --- |",
    ]
    for action in _actions(parser):
        if _commands(action) is not None or action.help == argparse.SUPPRESS:
            continue
        name = ", ".join(action.option_strings) or action.dest
        arity = str(action.nargs) if action.nargs is not None else "1"
        values = []
        if action.default is not None and action.default != argparse.SUPPRESS:
            values.append(str(action.default))
        if action.choices is not None:
            values.append("choices: " + ", ".join(str(value) for value in action.choices))
        help_text = (action.help or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{name}` | {arity} | {'yes' if action.required else 'no'} | "
            f"{'; '.join(values)} | {help_text} |"
        )
    return [*lines, ""]


def _parser_scopes(parser, scope=""):
    children = {
        name: child
        for action in _actions(parser)
        for name, child in (_commands(action) or {}).items()
    }
    yield scope, parser, children
    for name, child in children.items():
        yield from _parser_scopes(child, (scope + " " + name).strip())


def bash_completion() -> str:
    lines = [
        "# Generated from the odfa11y CLI parser.",
        "_odfa11y_complete() {",
        '  local current="${COMP_WORDS[COMP_CWORD]}" words="" scope="" token word',
        "  local index",
        "  COMPREPLY=()",
        "  for ((index=1; index<COMP_CWORD; index++)); do",
        '    token="${COMP_WORDS[index]}"',
        '    [ "$token" = "--" ] && return',
        '    [ "$index" = 1 ] && [ "$token" = "--json" ] && continue',
        '    case "$scope:$token" in',
    ]
    for scope, _parser, children in _parser_scopes(build_parser()):
        for name in children:
            next_scope = (scope + " " + name).strip()
            lines.append(f'      "{scope}:{name}") scope="{next_scope}" ;;')
    for scope, _parser, children in _parser_scopes(build_parser()):
        if scope and children:
            lines.append(f'      "{scope}:"*) return ;;')
    lines += ["      :*) return ;;", "    esac", "  done", '  case "$scope" in']
    for scope, parser, children in _parser_scopes(build_parser()):
        options = [
            flag for item in _actions(parser) for flag in item.option_strings if flag != "--json"
        ]
        words = " ".join([*children, *options])
        lines.append(f'    "{scope}") words="{words}" ;;')
    lines += [
        "  esac",
        '  [ "$COMP_CWORD" = 1 ] && words="$words --json"',
        '  while IFS= read -r word; do COMPREPLY+=("$word"); done '
        '< <(compgen -W "$words" -- "$current")',
        "}",
        "complete -o default -F _odfa11y_complete odfa11y",
    ]
    return "\n".join(lines) + "\n"


def manual_page() -> str:
    lines = [
        ".TH ODFA11Y 1",
        ".SH NAME",
        r"odfa11y \- audit and remediate accessibility",
        ".SH SYNOPSIS",
        ".B odfa11y",
        ".I [--json] command [options]",
        ".SH COMMANDS",
    ]
    for scope, parser, _children in _parser_scopes(build_parser()):
        if scope:
            lines.extend((".TP", f".B {scope}", parser.description or ""))
            flags = [option for item in _actions(parser) for option in item.option_strings]
            lines.append(", ".join(flag.replace("-", r"\-") for flag in flags))
    lines += [".SH EXIT STATUS", "Use odfa11y --help for the exit status vocabulary."]
    return "\n".join(lines) + "\n"


def cli_reference() -> str:
    """Describe all commands/options and shared exit values from their actual definitions.

    Returns
    -------
    str
        Deterministic generated CLI reference, independent of terminal width.

    """
    parser = build_parser()
    lines = [
        "# Command reference",
        "",
        "Generated from the CLI parser and core outcome vocabulary.",
        "Use `odfa11y COMMAND --help` for executable examples.",
        "Only the first token may select `--json`. Use `--` before literal option-like paths.",
        "Machine stdout is one UTF-8 envelope. A closed or failed stream can prevent delivery.",
        "Human audit and compare `--width` applies to results, usage and help once parsed.",
        "Overlong paths wrap for display. Machine payloads retain the original path.",
        "Values: 0 means a flag, 1 one value, + one or more, ? optional, * zero or more.",
        "",
        "## Global options",
        "",
    ]
    lines += _argument_reference(parser)
    for action in _actions(parser):
        commands = _commands(action)
        if commands is None:
            continue
        for name, command in commands.items():
            lines += [f"## {name}", "", command.description or "", ""]
            lines += _argument_reference(command)
            for child_action in _actions(command):
                for child_name, child in (_commands(child_action) or {}).items():
                    lines += [f"### {name} {child_name}", "", child.description or "", ""]
                    lines += _argument_reference(child)
    lines += ["## Exit statuses", "", "| Code | Outcome |", "| --- | --- |"]
    for status in OutcomeKind:
        lines.append(f"| {command_exit(status)} | {status.name.replace('_', ' ').title()} |")
    precedence = " > ".join(str(command_exit(status)) for status in reversed(OUTCOME_PRECEDENCE))
    lines += [
        "",
        f"Aggregation precedence: **{precedence}**.",
        "",
        'A passing dry run can have `publication="preview"`; a refused candidate exits 2.',
        "Execution errors retain status 3; invalid arguments/plans use 4.",
        "",
    ]
    return "\n".join(lines)


def schema_reference() -> str:
    """List shipped record schemas and their version values from generated contracts.

    Returns
    -------
    str
        Versioned machine-interface index.

    """
    lines = [
        "# JSON Schemas",
        "",
        "Draft 2020-12 schemas ship in `odfa11y/schemas`.",
        "Registered facts and decisions are closed vocabularies.",
        "",
        "| Interface | Schema version | Schema |",
        "| --- | --- | --- |",
    ]
    lines.append(
        f"| `cli` | {SCHEMA_VERSION} | [cli.schema.json](../src/odfa11y/schemas/cli.schema.json) |"
    )
    for contract in registered_contracts():
        lines.append(
            f"| `{contract.name}` | {contract.schema_version} | "
            f"[{contract.filename}](../src/odfa11y/schemas/{contract.filename}) |"
        )
    lines += [
        "",
        "The `audit` result always contains an `inputs` array; each input retains its reports.",
        "The `comparison` result contains its report, strict flag and typed outcome.",
        "The installed CLI wraps application records in the closed CLI envelope.",
        "Resolve its references from the installed schemas by their declared IDs.",
        "The `plan` result contains the source report and optional unanswered TOML template.",
        "The `plan-file` schema describes parsed TOML; its header owns `schema_version`.",
        "See [application API](API.md) and [evidence](EVIDENCE.md).",
        "",
    ]
    return "\n".join(lines)


def capability_reference() -> str:
    """Describe current doctor experiments without presenting cached tool verdicts."""
    lines = [
        "# Native capability probes",
        "",
        "Run `odfa11y --json doctor` to measure the installed tools and retain their",
        "identities, observed capabilities and reasons for unmeasured results.",
        "",
        "| Probe | Family | Meaning | Related rules | Requires veraPDF |",
        "| --- | --- | --- | --- | --- |",
    ]
    for spec in REGISTRY.values():
        for probe in spec.probes:
            rules = ", ".join(f"`{rule.id}`" for rule in probe.rules)
            lines.append(
                f"| `{probe.id}` | {probe.family.value} | {probe.id.meaning} | "
                f"{rules} | {'yes' if probe.requires_validator else 'no'} |"
            )
    lines += [
        "",
        "A verdict applies to that probe's authored input, tool identity and environment.",
        "It does not establish behavior for every document or platform. Unsupported results",
        "never waive document-level PDF gates. Execution failures remain separate from",
        "supported/unsupported observations; unavailable prerequisites leave explicit",
        "not-tested results. Runs and batches do not conduct these experiments.",
        "",
        "Complete the [document workflow](WORKFLOW.md) and",
        "[human acceptance checks](ACCESSIBILITY.md#human-acceptance) for the actual publication.",
        "",
    ]
    return "\n".join(lines)


def glossary_reference() -> str:
    """Generate shared vocabulary from core definitions and enum meanings."""
    lines = ["# Glossary", "", "## Terms", "", "| Term | Meaning |", "| --- | --- |"]
    lines.extend(f"| {term} | {meaning} |" for term, meaning in sorted(TERMS.items()))
    for enum_type in USER_ENUMS:
        lines.extend(["", f"## {enum_type.__name__}", "", "| Value | Meaning |", "| --- | --- |"])
        lines.extend(f"| `{member.value}` | {member.meaning} |" for member in enum_type)
    return "\n".join(lines) + "\n"


def main() -> int:
    """Write reference artifacts or fail when the committed copies are stale.

    Returns
    -------
    int
        Zero for current/generated references; one for stale check-mode outputs.

    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Fail instead of updating stale files."
    )
    args = parser.parse_args()
    stale = []
    artifacts = {
        SCHEMA_DIRECTORY / f"{name}.schema.json": json.dumps(
            schema, indent=2, sort_keys=True, ensure_ascii=False
        )
        + "\n"
        for name, schema in schemas().items()
    }
    plan_path = SCHEMA_DIRECTORY.parents[2] / "docs/PLAN.md"
    prose = plan_path.read_text(encoding="utf-8").split("<!-- generated decisions -->", 1)[0]
    artifacts[plan_path] = (
        prose.rstrip()
        + "\n\n<!-- generated decisions -->\n"
        + decision_reference(registered_kinds())
    )
    artifacts[plan_path.with_name("GLOSSARY.md")] = glossary_reference()
    artifacts[plan_path.with_name("CLI.md")] = cli_reference()
    artifacts[plan_path.with_name("SCHEMAS.md")] = schema_reference()
    artifacts[plan_path.with_name("CAPABILITIES.md")] = capability_reference()
    artifacts[plan_path.with_name("odfa11y.bash")] = bash_completion()
    artifacts[plan_path.with_name("odfa11y.1")] = manual_page()
    artifacts[plan_path.with_name("coverage.json")] = (
        json.dumps(coverage_map(), indent=2, ensure_ascii=False) + "\n"
    )
    rules_path = plan_path.with_name("RULES.md")
    reading = rules_path.read_text(encoding="utf-8").split("## Reading findings", 1)[1]
    artifacts[rules_path] = rule_reference() + "## Reading findings" + reading
    for path, expected in artifacts.items():
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != expected:
                stale.append(str(path))
        else:
            path.write_text(expected, encoding="utf-8")
    if stale:
        parser.exit(1, "Stale generated references:\n" + "\n".join(stale) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
