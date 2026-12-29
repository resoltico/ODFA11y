# SPDX-License-Identifier: AGPL-3.0-only
"""Define the final command surface with one help text per shared option."""

import argparse
import sys
from pathlib import Path
from typing import Never

from odfa11y import (
    InvalidOption,
    OutcomeKind,
    PdfTarget,
    Profile,
    Tools,
    WarningPolicy,
    __version__,
)

from . import writer
from .exit_codes import command_exit

HELP = {
    "dry_run": "Preview without writing output.",
    "format": "Output representation (default: text).",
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

    def __init__(self, parser: TerminalParser, message: str) -> None:
        super().__init__(command_exit(OutcomeKind.USAGE_ERROR))
        self.parser = parser
        self.message = message


class TerminalParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def _print_message(self, message, file=None) -> None:
        if message:
            if file is sys.stderr:
                writer.err(message, end="")
            else:
                writer.out(message, end="")

    def error(self, message: str) -> Never:
        raise ArgumentFailure(self, message)

    @property
    def output_modes(self) -> tuple[str, ...]:
        option = next((action for action in self._actions if action.dest == "format"), None)
        return tuple(option.choices or ()) if option is not None else ()

    def mode_for(self, arguments: list[str]) -> str:
        """Recognize an explicit format before a failed invocation can be dispatched."""
        for action in self._actions:
            if isinstance(action.choices, dict):
                child = action.choices.get(arguments[0]) if arguments else None
                if isinstance(child, TerminalParser):
                    return child.mode_for(arguments[1:])
        recognized = "text"
        tokens = iter(arguments)
        for argument in tokens:
            if argument == "--":
                break
            name, equals, attached = argument.partition("=")
            if name == "--format":
                value = attached if equals else next(tokens, "")
                if value in self.output_modes:
                    recognized = value
        return recognized


def build_parser() -> TerminalParser:
    parser = TerminalParser(
        prog="odfa11y",
        description="Audit, review, remediate and verify accessible documents.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        suggest_on_error=True,
        color=False,
        epilog=(
            "Workflow: audit, prepare a plan, review answers, remediate, run and verify evidence.\n"
            "Exit statuses: "
        )
        + "; ".join(f"{command_exit(value)}: {value.meaning}" for value in OutcomeKind),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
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
    p.add_argument("--output", type=Path, help="Write to a named output file.")
    _replace(p)
    p.add_argument(
        "--all",
        dest="include_all",
        action="store_true",
        help="Include optional overrides not raised by findings.",
    )
    _format(p)
    p = _command(
        planning,
        "check",
        "Compile reviewed answers without editing the source.",
        "odfa11y plan check source.odt plan.toml",
    )
    _source(p)
    p.add_argument("review", type=Path, help="Source-bound plan to check.")
    _format(p)

    p = _command(
        planning,
        "diff",
        "Compare two sets of explicit plan answers.",
        "odfa11y plan diff before.toml after.toml",
    )
    p.add_argument("before", type=Path, help="First current-format plan.")
    p.add_argument("after", type=Path, help="Second current-format plan.")
    _format(p)
    p = _command(
        planning,
        "format",
        "Render a current-format plan canonically.",
        "odfa11y plan format reviewed.toml --output canonical.toml",
    )
    p.add_argument("review", type=Path, help="Current-format plan to render.")
    p.add_argument("--output", type=Path, help="Write to a named output file.")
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
    _format(p)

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
    _format(p)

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

    p = _command(
        sub,
        "batch",
        "Execute independent batch-file items and retain progress.",
        "odfa11y batch batch.toml --output-dir batch-evidence",
    )
    p.add_argument(
        "batch_file", type=Path, help="Batch file listing document IDs, source paths and plans."
    )
    _run_options(p, require_output=False)
    p.add_argument("--dry-run", action="store_true", help=HELP["dry_run"])
    p.add_argument("--resume", action="store_true", help="Resume a matching batch journal.")
    p.add_argument("--generate-plans", action="store_true", help="Prepare unanswered plans only.")

    p = _command(
        sub,
        "verify-evidence",
        "Check recorded-file integrity without asserting accessibility.",
        "odfa11y verify-evidence evidence",
    )
    p.add_argument("directory", type=Path, help="Evidence bundle directory to verify.")
    p.add_argument("--review", type=Path, help="Evaluate a detached publication review.")
    p.add_argument(
        "--external-validator",
        type=Path,
        nargs=2,
        metavar=("DECLARATION", "REPORT"),
        help="Bind a detached external validator attachment without granting approval.",
    )
    _format(p)

    p = _command(
        sub,
        "doctor",
        "Measure native tool identities and scoped capability experiments.",
        "odfa11y doctor --format json",
    )
    _tools(p)
    _verapdf(p)
    _format(p)
    p = _command(sub, "config", "Show effective workflow settings.", "odfa11y config show")
    p.add_argument(
        "operation", choices=("show",), help="Inspect resolved options and their origins."
    )
    _workflow_settings(p)
    _format(p)

    p = _command(sub, "explain", "Explain a registered audit rule.", "odfa11y explain PDF007")
    p.add_argument("rule_id", help="Rule identifier from an audit report.")
    _format(p)

    return parser


def _command(sub, name: str, description: str, examples: str):
    return sub.add_parser(
        name,
        help=description,
        description=description,
        epilog="Examples:\n" + examples,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        suggest_on_error=True,
        color=False,
    )


def _source(parser) -> None:
    parser.add_argument("source", type=Path, help=HELP["source"])


def _format(parser, *, findings: bool = False) -> None:
    parser.add_argument(
        "--format",
        choices=("text", "json", "sarif") if findings else ("text", "json"),
        default="text",
        help=HELP["format"],
    )


def _report_options(parser) -> None:
    _format(parser, findings=True)
    parser.add_argument("--strict", action="store_true", help=HELP["strict"])
    parser.add_argument("--source-root", type=Path, help=HELP["source_root"])
    parser.add_argument("--output", type=Path, help="Write to a named output file.")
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


def _run_options(parser, *, require_output: bool = True) -> None:
    parser.add_argument("--output-dir", type=Path, required=require_output, help=HELP["output_dir"])
    _workflow_settings(parser)
    _format(parser)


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
