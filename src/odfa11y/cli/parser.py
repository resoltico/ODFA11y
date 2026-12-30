# SPDX-License-Identifier: AGPL-3.0-only
"""Define the final command surface with one help text per shared option."""

import argparse
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Never

from odfa11y.api import (
    WORKFLOW_OPTIONS,
    InvalidOption,
    OutcomeKind,
    PdfTarget,
    Tools,
    WorkflowOption,
)

from .exit_codes import command_exit
lazy from . import commands
lazy from .transport import Response

HELP = {
    "source": "Input document.",
    "destination": "Output file, distinct from the source.",
    "plan": "TOML plan with reviewed answers and a fidelity policy.",
    "output_dir": "Evidence output directory.",
    "soffice": "LibreOffice executable (default: PATH).",
    "verapdf": "veraPDF executable (default: PATH).",
    "replace": "Atomically replace an existing regular output file.",
    "source_root": "Confined source root, required for SARIF output.",
    "strict": "Reject warning findings as well as errors.",
}


class ArgumentFailure(SystemExit):
    """Retain the selected parser until the boundary chooses an error representation."""

    def __init__(self, parser: TerminalParser, message: str, *, width: int | None = None) -> None:
        super().__init__(command_exit(OutcomeKind.USAGE_ERROR))
        self.parser = parser
        self.message = message
        self.width = width


@dataclass(frozen=True, slots=True)
class Leaf:
    execute: Callable[[argparse.Namespace], Response]
    records: tuple[str, ...]
    raw: str | None = None
    wrapped_run: bool = False


class TerminalParser(argparse.ArgumentParser):
    def __init__(
        self, *args, path: tuple[str, ...] = (), leaf: Leaf | None = None, **kwargs
    ) -> None:
        self.path = path
        self.leaf = leaf
        self.arguments: list[argparse.Action] = []
        self._inherited_defaults: dict[str, object] = {}
        self._profile_options: dict[str, WorkflowOption] = {}
        self.children: dict[str, TerminalParser] = {}
        self._child_parsers = None
        kwargs.setdefault("allow_abbrev", False)
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)

    def add_argument(
        self,
        *args,
        inherited_default: object = None,
        profile_option: WorkflowOption | None = None,
        **kwargs,
    ) -> argparse.Action:
        action = super().add_argument(*args, **kwargs)
        self.arguments.append(action)
        if inherited_default is not None:
            self._inherited_defaults[action.dest] = inherited_default
        if profile_option is not None:
            self._profile_options[action.dest] = profile_option
        return action

    @property
    def scope(self) -> str | None:
        return " ".join(self.path) or None

    @property
    def payload_reference(self) -> str | None:
        return f"urn:odfa11y:schema:cli#/$defs/result-{'-'.join(self.path)}" if self.leaf else None

    def descriptor(self) -> dict:
        return {
            "path": list(self.path),
            "commands": list(self.children),
            "arguments": [
                _argument(
                    action,
                    self._inherited_defaults.get(action.dest, action.default),
                    self._profile_options.get(action.dest),
                )
                for action in self.arguments
            ],
            "outputs": []
            if self.leaf is None
            else ["text", "json", *([self.leaf.raw] if self.leaf.raw else [])],
            "result_schema": self.payload_reference,
        }

    def command(
        self, name: str, description: str, examples: str, leaf: Leaf | None = None
    ) -> TerminalParser:
        if self._child_parsers is None:
            self._child_parsers = self.add_subparsers(
                dest="command" if not self.path else "operation",
                required=True,
                help="Select an operation.",
            )
        child = self._child_parsers.add_parser(
            name,
            path=(*self.path, name),
            leaf=leaf,
            help=description,
            description=description,
            epilog="Examples:\n" + examples,
            formatter_class=argparse.RawDescriptionHelpFormatter,
            suggest_on_error=True,
            color=False,
        )
        self.children[name] = child
        _display_options(child)
        return child

    def parse_args(self, args=None, namespace=None):
        parsed, remaining = self.parse_known_args(args, namespace)
        selected = parsed._selected_parser
        if remaining:
            message = "unrecognized arguments: " + " ".join(remaining)
            raise ArgumentFailure(selected, message, width=getattr(parsed, "width", None))
        return parsed

    def parse_known_args(self, args=None, namespace=None):
        # argparse creates and merges a separate namespace for each subparser.
        # Let that merge carry the deepest selected parser back to parse_args.
        current = argparse.Namespace() if namespace is None else namespace
        current._selected_parser = self
        try:
            return super().parse_known_args(args, current)
        except ArgumentFailure as error:
            if error.parser is self:
                error.width = getattr(current, "width", None)
            raise

    def error(self, message: str) -> Never:
        raise ArgumentFailure(self, message)


class DisplayRequest(Exception):
    def __init__(self, parser: TerminalParser, *, version: bool, width: int | None) -> None:
        self.parser = parser
        self.version = version
        self.width = width


class _Show(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None) -> Never:
        raise DisplayRequest(
            parser, version=option_string == "--version", width=getattr(namespace, "width", None)
        )


CLI_CONTRACT = "odfa11y-cli/4"


def _display_options(parser: TerminalParser) -> None:
    parser.add_argument("-h", "--help", action=_Show, nargs=0, help="Show this help and exit.")
    parser.add_argument("--version", action=_Show, nargs=0, help="Show version and CLI contract.")


def _argument(
    action: argparse.Action, default: object, profile_option: WorkflowOption | None
) -> dict:
    arity = 1 if action.nargs is None else action.nargs
    descriptor = {
        "id": action.dest,
        "flags": action.option_strings,
        "arity": arity,
        "required": action.required if action.option_strings else arity not in {"?", "*"},
        "choices": [str(value) for value in (action.choices or ())],
        "default": None if default == argparse.SUPPRESS else default,
    }

    if profile_option is not None and (constraints := profile_option.profile_constraints):
        descriptor["choices"] = list(profile_option.choices)
        descriptor["profile_constraints"] = {
            profile.value: {
                target.value: assessment.as_dict() for target, assessment in targets.items()
            }
            for profile, targets in constraints.items()
        }
    return descriptor


def command_scopes(parser: TerminalParser | None = None) -> Iterator[TerminalParser]:
    """Traverse the same command paths used by parsing and execution."""
    root = parser if parser is not None else build_parser()
    yield root
    for child in root.children.values():
        yield from command_scopes(child)


def build_parser() -> TerminalParser:
    parser = TerminalParser(
        prog="odfa11y",
        description="Audit, review, remediate and verify accessible documents.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        suggest_on_error=True,
        color=False,
        epilog=(
            "Workflow: audit, prepare a plan, review answers, remediate, run and verify evidence.\n"
            "Inspect: audit, compare, doctor, explain.\n"
            "Prepare and publish: example, plan, remediate, export, run, batch.\n"
            "Verify and configure: evidence, config.\n"
            "Use --json only as the first token for one UTF-8 envelope. Use -- for literal paths.\n"
            "Exit statuses: "
        )
        + "; ".join(f"{command_exit(value)}: {value.meaning}" for value in OutcomeKind),
    )
    _display_options(parser)
    parser.add_argument(
        "--json", action="store_true", help="Select machine transport as the first token."
    )
    p = parser.command(
        "audit",
        "Inspect ODF or PDF inputs without changing them.",
        "odfa11y audit source.odt\nodfa11y audit exported.pdf --pdf-target ua1 --strict",
        Leaf(commands._audit, ("audit",), raw="raw-sarif"),
    )
    p.add_argument("sources", nargs="+", type=Path, help="One or more input documents.")
    p.add_argument(
        "--schema", action="store_true", help="Validate ODF against its declared schema."
    )
    p.add_argument(
        "--pdf-target",
        type=PdfTarget,
        choices=tuple(PdfTarget),
        help="Requested PDF conformance target.",
    )
    _verapdf(p)
    _timeout(p)
    _report_options(p)

    p = parser.command(
        "plan",
        "Create or check a source-bound plan.",
        "odfa11y plan create source.odt --output plan.toml",
    )
    planning = p
    p = planning.command(
        "create",
        "Prepare source-bound questions with explicit unanswered states.",
        "odfa11y plan create source.odt --output plan.toml",
        Leaf(commands._plan_create, ("plan",), raw="raw-toml"),
    )
    _source(p)
    p.add_argument("--output", required=True, help="Write to FILE, or use - for raw TOML stdout.")
    _replace(p)
    p.add_argument(
        "--all",
        dest="include_all",
        action="store_true",
        help="Include optional overrides not raised by findings.",
    )
    p = planning.command(
        "check",
        "Compile reviewed answers without editing the source.",
        "odfa11y plan check source.odt plan.toml",
        Leaf(commands._plan_check, ("plan-check",)),
    )
    _source(p)
    p.add_argument("review", type=Path, help="Source-bound plan to check.")

    p = planning.command(
        "diff",
        "Compare two sets of explicit plan answers.",
        "odfa11y plan diff before.toml after.toml",
        Leaf(commands._plan_diff, ("plan-diff",)),
    )
    p.add_argument("before", type=Path, help="First current-format plan.")
    p.add_argument("after", type=Path, help="Second current-format plan.")
    p = planning.command(
        "format",
        "Render a current-format plan canonically.",
        "odfa11y plan format reviewed.toml --output canonical.toml",
        Leaf(commands._plan_format, ("plan-format",), raw="raw-toml"),
    )
    p.add_argument("review", type=Path, help="Current-format plan to render.")
    p.add_argument("--output", required=True, help="Write to FILE, or use - for raw TOML stdout.")
    _replace(p)

    remediation = parser.command(
        "remediate",
        "Preview or publish changes under preservation and schema guards.",
        "odfa11y remediate preview source.odt --plan plan.toml",
    )
    p = remediation.command(
        "preview",
        "Preview the effect of reviewed answers.",
        "odfa11y remediate preview source.odt --plan plan.toml",
        Leaf(commands._remediate_preview, ("remediation",)),
    )
    _source(p)
    p.add_argument("--plan", type=Path, required=True, help=HELP["plan"])
    p = remediation.command(
        "publish",
        "Publish a guarded remediation candidate.",
        "odfa11y remediate publish source.odt --plan plan.toml --output reviewed.odt",
        Leaf(commands._remediate_publish, ("remediation",)),
    )
    _source(p)
    p.add_argument("--plan", type=Path, required=True, help=HELP["plan"])
    p.add_argument("--output", type=Path, required=True, help=HELP["destination"])
    _replace(p)

    p = parser.command(
        "export",
        "Publish a guarded native PDF export.",
        "odfa11y export reviewed.odt publication.pdf\n"
        "odfa11y audit publication.pdf --pdf-target ua1",
        Leaf(commands._export, ("export",)),
    )
    _source(p)
    p.add_argument("destination", type=Path, help=HELP["destination"])
    _tools(p)
    _replace(p)

    p = parser.command(
        "compare",
        "Compare source and candidate fidelity under an explicit policy.",
        "odfa11y compare source.odt reviewed.odt --diff-dir differences",
        Leaf(commands._compare, ("comparison",), raw="raw-sarif"),
    )
    _source(p)
    p.add_argument("candidate", type=Path, help="Candidate document to compare with the source.")
    p.add_argument("--plan", type=Path, help=HELP["plan"])
    p.add_argument("--diff-dir", type=Path, help="Directory for declared difference images.")
    _tools(p)
    _report_options(p)

    p = parser.command(
        "run",
        "Prepare, remediate and retain selected assurance evidence.",
        "odfa11y run source.odt --plan plan.toml --output-dir evidence --profile pdf",
        Leaf(
            commands._run,
            ("run-result", "run-interrupted", "run-output-failure"),
            wrapped_run=True,
        ),
    )
    _source(p)
    p.add_argument("--plan", type=Path, required=True, help=HELP["plan"])
    _run_options(p)
    p.add_argument("--private-validator-report", type=Path, help="Retain raw XML separately.")

    _batch_parser(parser, commands)

    p = parser.command(
        "evidence",
        "Verify and review a sealed evidence bundle.",
        "odfa11y evidence verify evidence",
    )
    evidence = p
    p = evidence.command(
        "verify",
        "Inspect bundle integrity, review and distribution disposition.",
        "odfa11y evidence verify evidence",
        Leaf(commands._verify, ("evidence-verification",)),
    )
    p.add_argument("directory", type=Path, help="Evidence bundle directory.")
    p.add_argument("--review", type=Path, help="Evaluate a detached final review.")
    p.add_argument(
        "--external-validator",
        type=Path,
        nargs=2,
        metavar=("DECLARATION", "REPORT"),
        help="Inspect a detached report binding.",
    )
    p = evidence.command(
        "prepare-review",
        "Prepare an unanswered review draft.",
        "odfa11y evidence prepare-review evidence --output draft.json",
        Leaf(commands._prepare_review, ("output-receipt",)),
    )
    p.add_argument("directory", type=Path, help="Sealed evidence bundle directory.")
    p.add_argument("--output", type=Path, required=True, help="Fresh detached output file.")
    p = evidence.command(
        "finalize-review",
        "Validate a draft and write a detached final decision.",
        "odfa11y evidence finalize-review evidence draft.json --output review.json",
        Leaf(commands._finalize_review, ("output-receipt",)),
    )
    p.add_argument("directory", type=Path, help="Sealed evidence bundle directory.")
    p.add_argument("draft", type=Path, help="Completed detached review draft.")
    p.add_argument("--output", type=Path, required=True, help="Fresh detached output file.")
    p = evidence.command(
        "prepare-attachment",
        "Bind an external report to an exact candidate PDF.",
        "odfa11y evidence prepare-attachment evidence report.pdf --tool PAC "
        "--scope accessibility --privacy reviewed --output declaration.json",
        Leaf(commands._prepare_attachment, ("output-receipt",)),
    )
    p.add_argument("directory", type=Path, help="Sealed evidence bundle directory.")
    p.add_argument("report", type=Path, help="External validator report to bind.")
    p.add_argument("--tool", required=True, help="Declared validation tool.")
    p.add_argument("--scope", required=True, help="Declared scope of inspection.")
    p.add_argument("--privacy", required=True, help="Declare how report privacy was reviewed.")
    p.add_argument("--output", type=Path, required=True, help="Fresh detached output file.")
    p = parser.command(
        "example", "Use the bundled first-run source.", "odfa11y example copy first-run.fodt"
    )
    example = p
    p = example.command(
        "copy",
        "Copy the bundled Writer example to a fresh file.",
        "odfa11y example copy first-run.fodt",
        Leaf(commands._example, ("output-receipt",)),
    )
    p.add_argument("destination", type=Path, help="Fresh Writer example output file.")

    p = parser.command(
        "doctor",
        "Measure native tool identities and scoped capability experiments.",
        "odfa11y --json doctor",
        Leaf(commands._doctor, ("doctor",)),
    )
    _tools(p)
    _verapdf(p)
    p = parser.command("config", "Inspect workflow configuration.", "odfa11y config show")
    settings = p
    p = settings.command(
        "show",
        "Show effective workflow settings and their origins.",
        "odfa11y config show --profile source",
        Leaf(commands._config, ("workflow-settings",)),
    )
    _workflow_settings(p)

    p = parser.command(
        "explain",
        "Explain a registered audit rule.",
        "odfa11y explain PDF007",
        Leaf(commands._explain, ("rule-explanation",)),
    )
    p.add_argument("rule_id", help="Rule identifier from an audit report.")

    return parser


def _source(parser) -> None:
    parser.add_argument("source", type=Path, help=HELP["source"])


def _report_options(parser) -> None:
    parser.add_argument("--strict", action="store_true", help=HELP["strict"])
    parser.add_argument("--source-root", type=Path, help=HELP["source_root"])
    parser.add_argument(
        "--sarif", metavar="FILE", help="Write SARIF to FILE, or use - for raw stdout."
    )
    parser.add_argument("--details", action="store_true", help="Include detailed observations.")
    _replace(parser)
    parser.add_argument("--quiet", action="store_true", help="Suppress progress updates.")
    parser.add_argument(
        "--width",
        type=_width,
        metavar="30-240",
        help="Override the terminal display width.",
    )
    parser.add_argument(
        "--severity",
        choices=("error", "warning", "info"),
        action="append",
        help="Include this severity in text findings.",
    )
    parser.add_argument("--rule", action="append", help="Include this rule in text findings.")
    parser.add_argument("--limit", type=_nonnegative, help="Maximum text finding rows per report.")
    parser.add_argument("--group", choices=("severity", "rule"), help="Group text findings.")


def _width(value: str) -> int:
    result = int(value)
    if result not in range(30, 241):
        message = "Display width must be between 30 and 240 columns."
        raise argparse.ArgumentTypeError(message)
    return result


def _nonnegative(value: str) -> int:
    result = int(value)
    if result < 0:
        message = "Select a nonnegative finding limit."
        raise argparse.ArgumentTypeError(message)
    return result


def _tools(parser) -> None:
    parser.add_argument("--soffice", help=HELP["soffice"])
    _timeout(parser)


def _verapdf(parser) -> None:
    parser.add_argument("--verapdf", help=HELP["verapdf"])


def _replace(parser) -> None:
    parser.add_argument("--replace", action="store_true", help=HELP["replace"])


def _timeout(parser) -> None:
    default = Tools().timeout
    parser.add_argument(
        "--timeout",
        type=_timeout_seconds,
        default=default,
        help=f"Seconds per native call (default: {default:g}).",
    )


def _timeout_seconds(value: str) -> float:
    try:
        return Tools(timeout=float(value)).timeout
    except (ValueError, InvalidOption) as error:
        message = (
            f"Invalid timeout {value!r}; require finite positive seconds within the portable range."
        )
        raise argparse.ArgumentTypeError(message) from error


def _batch_parser(root: TerminalParser, commands) -> None:
    parent = root.command(
        "batch",
        "Execute batch items, preview answers or generate plans.",
        "odfa11y batch run batch.toml --output-dir batch-evidence",
    )
    parser = parent.command(
        "run",
        "Execute batch items and retain a resumable journal.",
        "odfa11y batch run batch.toml --output-dir batch-evidence",
        Leaf(commands._batch, ("batch-result",)),
    )
    _batch_file(parser)
    _run_options(parser)
    parser.add_argument("--resume", action="store_true", help="Resume a matching batch journal.")
    parser = parent.command(
        "preview",
        "Preview batch answers without tool discovery or output.",
        "odfa11y batch preview batch.toml",
        Leaf(commands._batch_preview, ("batch-preview",)),
    )
    _batch_file(parser)
    parser = parent.command(
        "generate-plans",
        "Write unanswered plans without executing the batch.",
        "odfa11y batch generate-plans batch.toml --output-dir plans",
        Leaf(commands._batch_generate_plans, ("bulk-plan",)),
    )
    _batch_file(parser)
    parser.add_argument(
        "--output-dir", type=Path, required=True, help="Fresh plan output directory."
    )


def _batch_file(parser: TerminalParser) -> None:
    parser.add_argument(
        "batch_file", type=Path, help="Batch file listing document IDs, source paths and plans."
    )


def _run_options(parser) -> None:
    parser.add_argument("--output-dir", type=Path, required=True, help=HELP["output_dir"])
    _workflow_settings(parser)
    parser.add_argument("--quiet", action="store_true", help="Suppress progress updates.")


def _workflow_settings(parser) -> None:
    parser.add_argument("--config", type=Path, help="Read a named workflow TOML file.")
    for option in WORKFLOW_OPTIONS:
        suffix = (
            f" Default: {option.default:g}."
            if isinstance(option.default, float)
            else (f" Default: {option.default}." if option.default is not None else "")
        )
        constrained = option.profile_constraints is not None
        values = option.choices or None
        help_text = (
            option.profile_help
            if constrained
            else " ".join(
                f"{value}: {value.meaning}" for value in option.choices if hasattr(value, "meaning")
            )
        )
        parser.add_argument(
            option.flag,
            dest=option.id,
            inherited_default=option.default,
            profile_option=option if constrained else None,
            choices=None if constrained else values,
            metavar="{" + ",".join(option.choices) + "}" if constrained else option.metavar,
            help=" ".join(filter(None, (option.description + suffix, help_text))),
        )
