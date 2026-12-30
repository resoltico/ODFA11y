# SPDX-License-Identifier: AGPL-3.0-only
"""Generate published reference artifacts from their typed authorities."""

import argparse
import json
from pathlib import Path
from typing import cast

from odfa11y.application.settings import SettingReason, SettingState
from odfa11y.application.verify_evidence import DistributionReason
from odfa11y.cli.exit_codes import command_exit
from odfa11y.cli.parser import CLI_CONTRACT, TerminalParser, build_parser, command_scopes
from odfa11y.cli.transport import (
    CAPABILITIES,
    CAPABILITY_MARKER_PATTERN,
    CAPABILITY_NAME_PATTERN,
    DISCOVERY_VERSION,
    SCHEMA_VERSION,
)
from odfa11y.concepts.review import ReviewTopic
from odfa11y.contracts import JsonObject, JsonValue
from odfa11y.decisions import DecisionScope
from odfa11y.decisions.edit import Status
from odfa11y.errors import RemedyAction
from odfa11y.families import REGISTRY
from odfa11y.families.probes import CapabilityStatus, ProbeId
from odfa11y.families.text.tables.classification import TableKind
from odfa11y.glossary import TERMS
from odfa11y.odf import Family, Layout, Part, Use
from odfa11y.pdf.validation import PdfTarget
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
from odfa11y.run.record import QuestionArtifact
from odfa11y.run.review_plan import ReadinessReason
from odfa11y.schemas import generated_schemas, registered_contracts
from odfa11y.status import (
    OUTCOME_PRECEDENCE,
    CommitObservation,
    OutcomeKind,
    SkipReason,
    StageCompletion,
    StageGate,
)
from odfa11y.status import Profile as AssuranceProfile

SCHEMA_DIRECTORY = Path(__file__).resolve().parents[1] / "src/odfa11y/schemas"
FORMATS = {contract.name: contract.record for contract in registered_contracts()}


USER_ENUMS = (
    OutcomeKind,
    CommitObservation,
    SettingState,
    SettingReason,
    AssuranceProfile,
    Stage,
    Step,
    StepState,
    StageCompletion,
    StageGate,
    ReadinessReason,
    DistributionReason,
    QuestionArtifact,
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
    records["cli-version"] = _version_schema()
    return records


def _version_schema() -> JsonObject:
    marker: JsonObject = {"type": "string", "pattern": CAPABILITY_MARKER_PATTERN}
    properties: JsonObject = {
        "schema_version": {"const": DISCOVERY_VERSION},
        "kind": {"const": "version"},
        "version": {"type": "string", "minLength": 1},
        "cli_contract": marker,
        "capabilities": {
            "type": "object",
            "propertyNames": {"pattern": CAPABILITY_NAME_PATTERN},
            "additionalProperties": marker,
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:odfa11y:schema:cli-version",
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _cli_schema(records: dict[str, JsonObject]) -> JsonObject:
    def closed(**fields: JsonValue) -> JsonObject:
        return {
            "type": "object",
            "properties": fields,
            "required": list(fields),
            "additionalProperties": False,
        }

    def project(source: JsonObject, prefix: str) -> JsonObject:
        properties = cast("JsonObject", source["properties"])
        required = cast("list[str]", source["required"])
        fields: dict[str, JsonValue] = {
            field: {"$ref": f"{prefix}/properties/{field}"}
            for field in properties
            if field != "outcome_kind"
        }
        projection = closed(**fields)
        projection["required"] = [field for field in required if field in fields]
        return projection

    def record(name: str) -> JsonObject:
        source = records[name]
        return project(source, f"{source['$id']}#")

    primitive: JsonObject = {"type": "string"}
    optional: JsonObject = {"type": ["string", "null"]}
    strings: JsonObject = {"type": "array", "items": primitive}
    failure_source = records["invocation-failure"]
    failure_uri = f"{failure_source['$id']}#/properties/error"
    failure_properties = cast("JsonObject", failure_source["properties"])
    error_schema = cast("JsonObject", failure_properties["error"])
    failure_variants = cast("list[JsonObject]", error_schema["anyOf"])
    failure: JsonObject = {
        "anyOf": [
            project(source, f"{failure_uri}/anyOf/{index}")
            for index, source in enumerate(failure_variants)
        ]
    }
    outcome: JsonObject = {"enum": [kind.value for kind in OutcomeKind]}
    schema_version: JsonObject = {"const": SCHEMA_VERSION}
    publications: JsonObject = {
        "type": "object",
        "propertyNames": {"pattern": "^[a-z]+(?:-[a-z]+)*$"},
        "additionalProperties": {"enum": [state.value for state in CommitObservation]},
    }
    constraint: JsonObject = {
        "$ref": (
            "urn:odfa11y:schema:workflow-settings#/properties/applicability/additionalProperties"
        ),
    }
    target_constraints = closed(**{target.value: constraint for target in PdfTarget})
    argument_fields = closed(
        id=primitive,
        flags=strings,
        arity={"type": ["integer", "string"]},
        required={"type": "boolean"},
        choices=strings,
        default={"type": ["number", "string", "boolean", "null"]},
    )
    cast("JsonObject", argument_fields["properties"])["profile_constraints"] = closed(**{
        profile.value: target_constraints for profile in AssuranceProfile
    })
    results: list[JsonValue] = []
    definitions: JsonObject = {}
    for parser in command_scopes():
        reference = parser.payload_reference
        if parser.leaf is None or reference is None:
            continue
        variants: list[JsonValue] = [record(name) for name in parser.leaf.records]
        if parser.leaf.wrapped_run:
            variants[0] = closed(record=variants[0], evidence_directory=primitive)
        definitions[reference.rsplit("/", 1)[-1]] = (
            variants[0] if len(variants) == 1 else {"oneOf": variants}
        )
        results.append(
            closed(
                schema_version=schema_version,
                kind={"const": "result"},
                command={"const": parser.scope},
                outcome_kind=outcome,
                payload={"$ref": reference},
                publications=publications,
            )
        )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "urn:odfa11y:schema:cli",
        "$defs": definitions,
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
                kind={"const": "internal-failure"},
                command=optional,
                outcome_kind={"const": OutcomeKind.EXECUTION_FAILURE.value},
                publications=publications,
                next_action={"enum": ["verify-output", None]},
            ),
            closed(
                schema_version=schema_version,
                kind={"const": "help"},
                command=optional,
                text=primitive,
                descriptor=closed(
                    path=strings,
                    commands=strings,
                    arguments={"type": "array", "items": argument_fields},
                    outputs={
                        "type": "array",
                        "items": {
                            "enum": ["text", "json", "raw-toml", "raw-sarif"],
                        },
                    },
                    result_schema=optional,
                ),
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


def _argument_reference(parser: TerminalParser) -> list[str]:
    lines = [
        "| Argument | Values | Required | Default / choices | Help |",
        "| --- | --- | --- | --- | --- |",
    ]
    for action, argument in zip(parser.arguments, parser.descriptor()["arguments"], strict=True):
        if action.help == argparse.SUPPRESS:
            continue
        name = ", ".join(argument["flags"]) or argument["id"]
        arity = str(argument["arity"])
        values = []
        if argument["default"] is not None:
            values.append(str(argument["default"]))
        if argument["choices"]:
            values.append("choices: " + ", ".join(argument["choices"]))
        help_text = (action.help or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{name}` | {arity} | {'yes' if argument['required'] else 'no'} | "
            f"{'; '.join(values)} | {help_text} |"
        )
    return [*lines, ""]


def bash_completion() -> str:
    scopes = tuple(command_scopes())
    lines = [
        "# Generated from the odfa11y CLI bindings.",
        "_odfa11y_complete() {",
        '  local current="${COMP_WORDS[COMP_CWORD]}" words="" scope="" token word',
        "  local index root_terminated=0 pending=0",
        "  COMPREPLY=()",
        "  for ((index=1; index<COMP_CWORD; index++)); do",
        '    token="${COMP_WORDS[index]}"',
        "    if ((pending)); then ((pending--)); continue; fi",
        '    [ "$index" = 1 ] && [ "$token" = "--json" ] && continue',
        '    if [ "$token" = "--" ]; then',
        '      if [ -z "$scope" ] && ((!root_terminated)); then',
        "        root_terminated=1",
        "        continue",
        "      fi",
        "      return",
        "    fi",
        '    case "$scope:$token" in',
    ]
    for parser in scopes:
        scope = parser.scope or ""
        for name, child in parser.children.items():
            lines.append(f'      "{scope}:{name}") scope="{child.scope}" ;;')
        if parser.leaf:
            for argument in parser.descriptor()["arguments"]:
                flags, arity = argument["flags"], argument["arity"]
                if flags and isinstance(arity, int) and arity > 0:
                    patterns = "|".join(f'"{scope}:{flag}"' for flag in flags)
                    lines.append(f"      {patterns}) pending={arity} ;;")
    for parser in scopes:
        if parser.scope and parser.children:
            lines.append(f'      "{parser.scope}:"*) return ;;')
    lines += [
        "      :*) return ;;",
        "    esac",
        "  done",
        "  ((pending)) && return",
        '  case "$scope" in',
    ]
    for parser in scopes:
        scope = parser.scope or ""
        options = [
            flag for item in parser.arguments for flag in item.option_strings if flag != "--json"
        ]
        words = " ".join([*parser.children, *options])
        if not scope:
            lines.append('    "")')
            lines.append(f'      if ((root_terminated)); then words="{" ".join(parser.children)}"')
            lines.append(f'      else words="{words}"; fi ;;')
        else:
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
    for parser in command_scopes():
        if parser.scope:
            lines.extend((".TP", f".B {parser.scope}", parser.description or ""))
            operands = [item.dest for item in parser.arguments if not item.option_strings]
            if operands:
                lines.append(".I " + " ".join(operands))
            flags = [option for item in parser.arguments for option in item.option_strings]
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
        "Use `odfa11y --json COMMAND --help` for the command descriptor.",
        "The descriptor gives operand and flag IDs, arity, requiredness, choices, "
        "output modes and the payload schema reference.",
        "Only the first token may select `--json`. Use `--` before literal option-like paths.",
        f"Successful `odfa11y --json --version` uses discovery schema {DISCOVERY_VERSION}.",
        f"It advertises CLI family `{CLI_CONTRACT}`; command responses retain envelope schema "
        f"{SCHEMA_VERSION}.",
        "Validate discovery, then require the CLI family and the capability marker for the "
        "operation you will invoke.",
        "Machine stdout is one UTF-8 frame. A closed or failed stream can prevent delivery.",
        "Result and internal-failure frames report publication separately for each output role.",
        "Commit records visibility. Check the output receipt for durability details.",
        "A named output withheld by cancellation is unpublished, even if staging never began.",
        "Verify any committed or unknown output before retrying an internal failure.",
        "Human and raw response failures report known publication facts on stderr when available.",
        "The CLI attempts to deliver at most one response on stdout. "
        "An attempt can use multiple writes.",
        "Delivery failure can leave a partial response. "
        "The CLI ends the attempt without a replacement.",
        "Interrupted terminal progress can leave a partial line. A separate cancellation notice "
        "can still reach usable stderr.",
        "The console adapts terminal delivery only for interactive progress and restores "
        "the terminal before the final response.",
        "The console owns terminal encoding for progress and diagnostics. Embedded callers "
        "keep ownership of their text streams and of any interrupted write buffer.",
        "Standalone entry points latch Ctrl+C and SIGTERM for cooperative cancellation. "
        "On Windows they also accept Ctrl+Break from the console.",
        "Cancellation is observed at safe work, native wait and delivery boundaries. "
        "A single library or filesystem call and caller-owned callbacks can take longer.",
        "After confirmed response delivery, a later cooperative stop preserves the exit status.",
        "On POSIX, an invocation-owned worker isolates blocking terminal, pipe and socket writes. "
        "It preserves inherited descriptor modes and timers, remains in the CLI job, "
        "and lets the CLI handle SIGINT and SIGTERM.",
        "The worker exits on loss of the CLI when it can run. A stopped worker can observe "
        "owner death only after the operating system resumes or terminates it.",
        "The worker waits for readiness and sizes FIFO writes using the descriptor's "
        "atomic-write limit, with a conservative POSIX minimum when unavailable. "
        "A concurrent writer can fill the destination after readiness. A write already in the "
        "kernel can complete during suspension or forced termination.",
        "Windows checks for cancellation before and after a synchronous console write. "
        "A blocked interactive console can delay Ctrl+C or Ctrl+Break delivery. "
        "An in-progress console write can continue once draining resumes.",
        "For automation, redirect stdout and stderr, drain both concurrently, "
        "and check response completeness and the process exit status.",
        "Embedded CLI calls use the host's signal handlers.",
        "Help and refusal text can fall back to plain text if layout fails.",
        "A diagnostic layout failure can use plain stderr while ready raw stdout is delivered.",
        "Human audit and compare `--width` applies to results, usage and help once parsed.",
        "Overlong paths wrap for display. Machine payloads retain the original path.",
        "Values: 0 means a flag, 1 one value, + one or more, ? optional, * zero or more.",
        "",
        "## Global options",
        "",
    ]
    lines += _argument_reference(parser)
    for command in command_scopes(parser):
        if command.scope:
            heading = "#" * (len(command.path) + 1)
            lines += [f"{heading} {command.scope}", "", command.description or "", ""]
            if command.payload_reference:
                lines += [f"Machine result schema: `{command.payload_reference}`.", ""]
            lines += _argument_reference(command)
    lines += ["## Exit statuses", "", "| Code | Outcome | Meaning |", "| --- | --- | --- |"]
    for status in OutcomeKind:
        lines.append(f"| {command_exit(status)} | `{status.value}` | {status.meaning} |")
    precedence = " > ".join(str(command_exit(status)) for status in reversed(OUTCOME_PRECEDENCE))
    lines += [
        "",
        f"Aggregation precedence: **{precedence}**.",
        "",
        'A successful remediation preview reports `publication="preview"`. '
        "A guard refusal exits 2.",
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
    lines.append(
        f"| `cli-version` | {DISCOVERY_VERSION} | "
        "[cli-version.schema.json](../src/odfa11y/schemas/cli-version.schema.json) |"
    )
    for contract in registered_contracts():
        lines.append(
            f"| `{contract.name}` | {contract.schema_version} | "
            f"[{contract.filename}](../src/odfa11y/schemas/{contract.filename}) |"
        )
    lines += [
        "",
        "Audit v4 retains observed reports in `inputs`, including a built-in PDF report",
        "whose validator was interrupted. `unmeasured_inputs` gives the remaining operand paths.",
        "`interruption` describes an inspection stop. A SARIF-only stop belongs to the",
        "independent representation, whose named output stays unpublished.",
        "The `comparison` result retains inspection and requested representation facts.",
        "The CLI envelope carries the invocation outcome and a command-specific payload.",
        "Successful version discovery uses its own schema. Capability names and revision "
        "markers may evolve without changing discovery.",
        "Clients check support for their chosen feature and validate its exact result contract.",
        "",
        "| Feature | Current marker | Result contract |",
        "| --- | --- | --- |",
        f"| Audit JSON | `{CAPABILITIES['audit']}` | `cli.schema.json`, audit payload |",
        f"| Batch | `{CAPABILITIES['batch']}` | `batch-result.schema.json` |",
        f"| Detached evidence | `{CAPABILITIES['evidence']}` | "
        "`evidence-verification.schema.json` and [detached records](EVIDENCE.md) |",
        f"| Raw SARIF | `{CAPABILITIES['sarif']}` | "
        "SARIF 2.1.0 and the [ODFA11y projection](SARIF.md) |",
        "",
        "Resolve its references from the installed schemas by their declared IDs.",
        "The `plan` result carries the source report and the requested TOML representation.",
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
