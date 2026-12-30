# SPDX-License-Identifier: AGPL-3.0-only
"""Define the final command surface with one help text per shared option."""

import argparse
from pathlib import Path
from typing import Never

from odfa11y import (
    InvalidOption,
    OutcomeKind,
    PdfTarget,
    Profile,
    Tools,
    WarningPolicy,
)

from .exit_codes import command_exit

HELP = {
    "dry_run": "Preview without writing output.",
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


class TerminalParser(argparse.ArgumentParser):
    _batch_execution_options: tuple[tuple[str, str, object], ...] = ()

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("allow_abbrev", False)
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)

    def parse_args(self, args=None, namespace=None):
        parsed, remaining = self.parse_known_args(args, namespace)
        selected = parsed._selected_parser
        del parsed._selected_parser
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
            parsed, remaining = super().parse_known_args(args, current)
            if self._batch_execution_options and not remaining:
                _select_batch_mode(self, parsed, self._batch_execution_options)
        except ArgumentFailure as error:
            if error.parser is self:
                error.width = getattr(current, "width", None)
            raise
        return parsed, remaining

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


CLI_CONTRACT = "odfa11y-cli/1"


def _display_options(parser: TerminalParser) -> None:
    parser.add_argument("-h", "--help", action=_Show, nargs=0, help="Show this help and exit.")
    parser.add_argument("--version", action=_Show, nargs=0, help="Show version and CLI contract.")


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
    sub = parser.add_subparsers(dest="command", required=True)
    p = _command(
        sub,
        "audit",
        "Inspect ODF or PDF inputs without changing them.",
        "odfa11y audit source.odt\nodfa11y audit exported.pdf --pdf-target ua1 --strict",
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

    p = _command(
        sub,
        "plan",
        "Create or check a source-bound plan.",
        "odfa11y plan create source.odt --output plan.toml",
    )
    planning = p.add_subparsers(
        dest="plan_command", required=True, help="Create a plan or check reviewed answers."
    )
    p = _command(
        planning,
        "create",
        "Prepare source-bound questions with explicit unanswered states.",
        "odfa11y plan create source.odt --output plan.toml",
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
    p = _command(
        planning,
        "check",
        "Compile reviewed answers without editing the source.",
        "odfa11y plan check source.odt plan.toml",
    )
    _source(p)
    p.add_argument("review", type=Path, help="Source-bound plan to check.")

    p = _command(
        planning,
        "diff",
        "Compare two sets of explicit plan answers.",
        "odfa11y plan diff before.toml after.toml",
    )
    p.add_argument("before", type=Path, help="First current-format plan.")
    p.add_argument("after", type=Path, help="Second current-format plan.")
    p = _command(
        planning,
        "format",
        "Render a current-format plan canonically.",
        "odfa11y plan format reviewed.toml --output canonical.toml",
    )
    p.add_argument("review", type=Path, help="Current-format plan to render.")
    p.add_argument("--output", required=True, help="Write to FILE, or use - for raw TOML stdout.")
    _replace(p)

    p = _command(
        sub,
        "remediate",
        "Apply reviewed answers under preservation and schema guards.",
        "odfa11y remediate source.odt reviewed.odt --plan plan.toml --dry-run",
    )
    _source(p)
    p.add_argument("destination", type=Path, help=HELP["destination"])
    p.add_argument("--plan", type=Path, required=True, help=HELP["plan"])
    p.add_argument(
        "--dry-run",
        action="store_true",
        help=HELP["dry_run"],
    )
    _replace(p)

    p = _command(
        sub,
        "export",
        "Publish a guarded native PDF export.",
        "odfa11y export reviewed.odt publication.pdf\n"
        "odfa11y audit publication.pdf --pdf-target ua1",
    )
    _source(p)
    p.add_argument("destination", type=Path, help=HELP["destination"])
    _tools(p)
    _replace(p)

    p = _command(
        sub,
        "compare",
        "Compare source and candidate fidelity under an explicit policy.",
        "odfa11y compare source.odt reviewed.odt --diff-dir differences",
    )
    _source(p)
    p.add_argument("candidate", type=Path, help="Candidate document to compare with the source.")
    p.add_argument("--plan", type=Path, help=HELP["plan"])
    p.add_argument("--diff-dir", type=Path, help="Directory for declared difference images.")
    _tools(p)
    _report_options(p)

    p = _command(
        sub,
        "run",
        "Prepare, remediate and retain selected assurance evidence.",
        "odfa11y run source.odt --plan plan.toml --output-dir evidence --profile pdf",
    )
    _source(p)
    p.add_argument("--plan", type=Path, required=True, help=HELP["plan"])
    _run_options(p)
    p.add_argument("--private-validator-report", type=Path, help="Retain raw XML separately.")

    _batch_parser(sub)

    p = _command(
        sub,
        "evidence",
        "Verify and review a sealed evidence bundle.",
        "odfa11y evidence verify evidence",
    )
    evidence = p.add_subparsers(
        dest="evidence_command", required=True, help="Select an evidence operation."
    )
    p = _command(
        evidence,
        "verify",
        "Inspect bundle integrity, review and distribution disposition.",
        "odfa11y evidence verify evidence",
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
    p = _command(
        evidence,
        "prepare-review",
        "Prepare an unanswered review draft.",
        "odfa11y evidence prepare-review evidence --output draft.json",
    )
    p.add_argument("directory", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p = _command(
        evidence,
        "finalize-review",
        "Validate a draft and write a detached final decision.",
        "odfa11y evidence finalize-review evidence draft.json --output review.json",
    )
    p.add_argument("directory", type=Path)
    p.add_argument("draft", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p = _command(
        evidence,
        "prepare-attachment",
        "Bind an external report to an exact candidate PDF.",
        "odfa11y evidence prepare-attachment evidence report.pdf --tool PAC "
        "--scope accessibility --privacy reviewed --output declaration.json",
    )
    p.add_argument("directory", type=Path)
    p.add_argument("report", type=Path)
    for option in ("tool", "scope", "privacy"):
        p.add_argument("--" + option, required=True)
    p.add_argument("--output", type=Path, required=True)
    p = _command(
        sub, "example", "Use the bundled first-run source.", "odfa11y example copy first-run.fodt"
    )
    example = p.add_subparsers(
        dest="example_command", required=True, help="Select an example operation."
    )
    p = _command(
        example,
        "copy",
        "Copy the bundled Writer example to a fresh file.",
        "odfa11y example copy first-run.fodt",
    )
    p.add_argument("destination", type=Path)

    p = _command(
        sub,
        "doctor",
        "Measure native tool identities and scoped capability experiments.",
        "odfa11y --json doctor",
    )
    _tools(p)
    _verapdf(p)
    p = _command(sub, "config", "Inspect workflow configuration.", "odfa11y config show")
    settings = p.add_subparsers(
        dest="config_command", required=True, help="Select a configuration operation."
    )
    p = _command(
        settings,
        "show",
        "Show effective workflow settings and their origins.",
        "odfa11y config show --profile source",
    )
    _workflow_settings(p)

    p = _command(sub, "explain", "Explain a registered audit rule.", "odfa11y explain PDF007")
    p.add_argument("rule_id", help="Rule identifier from an audit report.")

    return parser


def _command(sub, name: str, description: str, examples: str):
    parser = sub.add_parser(
        name,
        help=description,
        description=description,
        epilog="Examples:\n" + examples,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        suggest_on_error=True,
        color=False,
    )
    _display_options(parser)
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


def _timeout(parser, *, inherit=False) -> None:
    default = Tools().timeout
    parser.add_argument(
        "--timeout",
        type=_timeout_seconds,
        default=None if inherit else default,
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


def _profile_value(value: str) -> Profile:
    try:
        return Profile.parse(value)
    except InvalidOption as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _batch_parser(sub) -> None:
    parser = _command(
        sub,
        "batch",
        "Execute batch items, preview answers or generate plans. "
        "Workflow settings and resume apply only to batch execution.",
        "odfa11y batch batch.toml --output-dir batch-evidence\n"
        "odfa11y batch batch.toml --dry-run\n"
        "odfa11y batch batch.toml --generate-plans --output-dir plans",
    )
    parser.add_argument(
        "batch_file", type=Path, help="Batch file listing document IDs, source paths and plans."
    )
    parser.add_argument("--output-dir", type=Path, help=HELP["output_dir"])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true", help=HELP["dry_run"])
    modes.add_argument(
        "--generate-plans", action="store_true", help="Prepare unanswered plans only."
    )
    execution = parser.add_argument_group("Batch execution only")
    _workflow_settings(execution)
    execution.add_argument("--resume", action="store_true", help="Resume a matching batch journal.")
    # Absence stays distinguishable from explicitly supplying a default value.
    parser._batch_execution_options = tuple(
        (action.dest, action.option_strings[0], action.default)
        for action in execution._group_actions
    )
    for action in execution._group_actions:
        action.default = argparse.SUPPRESS


def _select_batch_mode(
    parser: TerminalParser,
    parsed: argparse.Namespace,
    execution_options: tuple[tuple[str, str, object], ...],
) -> None:
    if parsed.dry_run or parsed.generate_plans:
        selector = "--dry-run" if parsed.dry_run else "--generate-plans"
        forbidden = [option for dest, option, _ in execution_options if hasattr(parsed, dest)]
        if parsed.dry_run and parsed.output_dir is not None:
            forbidden.append("--output-dir")
        if forbidden:
            parser.error(f"{selector} does not accept {', '.join(forbidden)}.")
    if not parsed.dry_run and parsed.output_dir is None:
        parser.error("Batch execution and plan generation require --output-dir.")
    if parsed.dry_run:
        parsed.batch_mode = "preview"
    elif parsed.generate_plans:
        parsed.batch_mode = "generate-plans"
    else:
        parsed.batch_mode = "run"
        for dest, _, default in execution_options:
            if not hasattr(parsed, dest):
                setattr(parsed, dest, default)


def _run_options(parser) -> None:
    parser.add_argument("--output-dir", type=Path, required=True, help=HELP["output_dir"])
    _workflow_settings(parser)


def _workflow_settings(parser) -> None:
    parser.add_argument("--config", type=Path, help="Read a named workflow TOML file.")
    parser.add_argument(
        "--profile",
        type=_profile_value,
        choices=tuple(Profile),
        help="Workflow depth (default: pdf). "
        + " ".join(f"{value.value} — {value.meaning}" for value in Profile),
    )
    parser.add_argument(
        "--warning-policy",
        type=WarningPolicy,
        choices=tuple(WarningPolicy),
        help="Advisory warning treatment.",
    )
    parser.add_argument(
        "--pdf-target",
        type=PdfTarget,
        choices=tuple(PdfTarget),
        help="Requested PDF conformance target.",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress progress updates.")
    parser.add_argument("--wall-time", type=_timeout_seconds, help="Wall-time budget in seconds.")
    parser.add_argument("--evidence-bytes", type=int, help="Maximum retained evidence bytes.")
    parser.add_argument("--soffice", help=HELP["soffice"])
    _verapdf(parser)
    _timeout(parser, inherit=True)
