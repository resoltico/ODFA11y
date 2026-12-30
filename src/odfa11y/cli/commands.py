# SPDX-License-Identifier: AGPL-3.0-only
"""Bind canonical parser arguments and return one response per invocation."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import odfa11y as api

from . import writer
from .exit_codes import command_exit
from .parser import CLI_CONTRACT, ArgumentFailure, DisplayRequest, build_parser
from .progress import progress_callback
from .text import (
    audit_next_step,
    render_batch,
    render_doctor,
    render_remediation,
    render_reports,
    render_run,
    render_verdict,
    terminal_text,
)
from .transport import Response, envelope, invocation_error, version


def main(argv: list[str] | None = None, *, native_tools: api.NativeTools | None = None) -> int:
    supplied = sys.argv[1:] if argv is None else argv
    try:
        return _dispatch(supplied, native_tools, process=argv is None)
    except writer.OutputUnavailable:
        return command_exit(api.OutcomeKind.EXECUTION_FAILURE)


def _dispatch(supplied, native_tools, *, process: bool) -> int:
    machine = supplied[:1] == ["--json"]
    command = None
    if not supplied:
        writer.err(build_parser().format_help(), end="")
        return command_exit(api.OutcomeKind.USAGE_ERROR)
    try:
        args = _parse(supplied, machine=machine)
        args.native_tools = native_tools
        args.format = "json" if machine else "text"
        command = _command_name(args)
        response = _HANDLERS[args.command](args)
    except DisplayRequest as request:
        return _display(request, machine=machine)
    except ArgumentFailure as error:
        return invocation_error(
            api.InvalidOption(error.message),
            machine=machine,
            command=_scope(error.parser.prog),
            usage=error.parser.format_usage(),
        )
    except KeyboardInterrupt:
        error = api.OdfA11yError("Command interrupted.")
        return invocation_error(error, machine=machine, command=command)
    except writer.OutputUnavailable:
        raise
    except OSError as error:
        return invocation_error(api.IoFailure.from_oserror(error), machine=machine, command=command)
    except api.OdfA11yError as error:
        return invocation_error(error, machine=machine, command=command)
    except Exception:
        if not machine or not process:
            raise
        error = api.OdfA11yError("Unexpected internal command failure.")
        return invocation_error(error, machine=True, command=command)
    return response.write(machine=machine, command=command)


def _parse(supplied: list[str], *, machine: bool) -> argparse.Namespace:
    parser = build_parser()
    selected = supplied[1:] if machine else supplied
    _require_scalar_arguments(selected)
    # The root terminator is part of the parser grammar. A later terminator
    # belongs to the command and protects its literal operands from this check.
    options = selected[1:] if selected[:1] == ["--"] else selected
    if _has_selector(options):
        parser.error("--json selects transport only as the first token.")
    return parser.parse_args(selected)


def _display(request: DisplayRequest, *, machine: bool) -> int:
    if request.version and machine:
        envelope("version", **version())
    elif request.version:
        writer.out(f"odfa11y {api.__version__} ({CLI_CONTRACT})")
    elif machine:
        envelope("help", command=_scope(request.parser.prog), text=request.parser.format_help())
    else:
        writer.out(request.parser.format_help(), end="")
    return 0


def _has_selector(selected: list[str]) -> bool:
    for argument in selected:
        if argument == "--":
            break
        if argument.partition("=")[0] == "--json":
            return True
    return False


def _require_scalar_arguments(arguments: list[str]) -> None:
    for argument in arguments:
        try:
            argument.encode("utf-8")
        except UnicodeEncodeError as error:
            message = f"An argument is not Unicode text: {argument!a}"
            raise api.InvalidOption(message) from error


def _scope(prog: str) -> str | None:
    return prog.removeprefix("odfa11y").strip() or None


def _command_name(args: argparse.Namespace) -> str:
    child = getattr(args, args.command + "_command", None)
    if args.command == "config":
        child = args.operation
    if args.command == "batch":
        child = "preview" if args.dry_run else "generate-plans" if args.generate_plans else None
    return f"{args.command} {child}" if child else args.command


def _tools(args) -> api.Tools:
    return api.Tools(
        soffice=getattr(args, "soffice", None),
        verapdf=getattr(args, "verapdf", None),
        timeout=args.timeout,
    )


def _observer(args):
    return (
        None
        if getattr(args, "quiet", False) or getattr(args, "sarif", None) is not None
        else progress_callback(args.format)
    )


def _report_request(args) -> api.SarifOptions | None:
    sarif = args.sarif
    if (args.source_root is None) != (sarif is None):
        message = "Select --source-root together with --sarif."
        raise api.InvalidOption(message)
    if sarif == "-" and args.format == "json":
        message = "Raw SARIF stdout cannot be combined with --json."
        raise api.InvalidOption(message)
    if (args.format == "json" or sarif is not None) and any(
        getattr(args, option) is not None and getattr(args, option) is not False
        for option in ("details", "width", "severity", "rule", "group", "limit")
    ):
        message = "Details, width and finding filters require human text output."
        raise api.InvalidOption(message)
    for rule in args.rule or ():
        api.explain_rule(rule)
    if args.replace and sarif in {None, "-"}:
        message = "Report replacement requires a named SARIF output."
        raise api.InvalidOption(message)
    return api.SarifOptions(args.source_root) if sarif is not None else None


def _audit(args) -> Response:
    inputs = tuple(args.sources)
    options = _report_request(args)
    return _finding_response(
        args,
        inputs,
        lambda: api.audit(
            args.sources,
            tools=_tools(args),
            schema=args.schema,
            pdf_target=args.pdf_target,
            strict=args.strict,
            sarif=options,
            observer=_observer(args),
            native_tools=args.native_tools,
        ),
    )


def _compare(args) -> Response:
    inputs = tuple(value for value in (args.source, args.candidate, args.plan) if value is not None)
    options = _report_request(args)
    return _finding_response(
        args,
        inputs,
        lambda: api.compare(
            args.source,
            args.candidate,
            tools=_tools(args),
            plan=args.plan,
            diff_dir=args.diff_dir,
            strict=args.strict,
            sarif=options,
            observer=_observer(args),
            native_tools=args.native_tools,
        ),
    )


def _finding_response(args, inputs, operation) -> Response:
    destination = Path(args.sarif) if args.sarif not in {None, "-"} else None
    if destination is not None and (receipt := _check_named_report(destination, inputs, args)):
        return Response(
            receipt.outcome_kind,
            {"report": None, "output": receipt.as_dict(), "failure": None},
            text=_receipt_text(receipt),
        )
    failure = None
    result = None
    try:
        result = operation()
        outcome = result.outcome_kind
        if args.sarif is not None:
            log = result.as_sarif()
    except (api.OdfA11yError, OSError) as exc:
        error = api.IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
        if args.sarif is None:
            raise
        outcome = result.outcome_kind if result is not None else error.outcome_kind
        invocation = api.InvocationFailure(api.sarif_failure(error))
        log = invocation.as_sarif(exit_code=command_exit(outcome))
        failure = invocation.as_dict()["error"]
    if args.sarif is not None:
        raw = api.render_json(log) + "\n"
        if destination is None:
            return Response(outcome, raw=raw)
        receipt = _publish_report(destination, raw, inputs, args)
        payload = {
            "report": result.as_dict() if result is not None else None,
            "output": receipt.as_dict(),
            "failure": failure,
        }
        return Response(
            api.combine_statuses((outcome, receipt.outcome_kind)),
            payload,
            text=_receipt_text(receipt)
            + f"\nInspection exit {command_exit(outcome)}. Command exit "
            + f"{command_exit(api.combine_statuses((outcome, receipt.outcome_kind)))}.",
        )
    if result is None:
        message = "The findings command completed without a report."
        raise RuntimeError(message)
    reports = result.reports if isinstance(result, api.AuditResult) else (result.report,)
    text = _render_findings(args, reports, outcome, result.strict)
    diagnostic = ""
    if isinstance(result, api.AuditResult):
        if hint := audit_next_step(result):
            text += "\n" + hint
        diagnostic = "\n".join(
            f"error: Cannot audit {terminal_text(item.source)}: {terminal_text(item.error)}"
            for item in result.failures
        )
    return Response(outcome, result.as_dict(), text, diagnostic)


def _check_named_report(path: Path, inputs: tuple[Path, ...], args) -> api.OutputReceipt | None:
    try:
        api.check_report_destination(
            path, inputs, replace=args.replace, diff_dir=getattr(args, "diff_dir", None)
        )
    except (api.OdfA11yError, OSError) as exc:
        error = api.IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
        failure = error.as_record()
        state = "refused" if failure.outcome_kind == api.OutcomeKind.USAGE_ERROR else "failed"
        return api.OutputReceipt(str(path), "application/sarif+json", state, failure)
    return None


def _publish_report(path: Path, raw: str, inputs: tuple[Path, ...], args) -> api.OutputReceipt:
    if refusal := _check_named_report(path, inputs, args):
        return refusal
    return api.publish_output(
        path, raw.encode("utf-8"), "application/sarif+json", replace=args.replace
    )


def _receipt_text(receipt: api.OutputReceipt) -> str:
    path = terminal_text(receipt.destination)
    if receipt.failure:
        return f"Output {receipt.state}: {path}\n{terminal_text(receipt.failure.message)}"
    return f"Wrote {receipt.media_type} to {path}."


def _file_response(receipt: api.OutputReceipt) -> Response:
    return Response(receipt.outcome_kind, receipt.as_dict(), _receipt_text(receipt))


def _plan(args) -> Response:
    if args.plan_command == "diff":
        difference = api.diff_plans(args.before, args.after)
        lines = difference.answer_diff.splitlines()
        delta = "\n".join(map(terminal_text, lines)) if lines else "No answer changes."
        return Response(
            api.OutcomeKind.PASSED,
            difference.as_dict(),
            f"Source SHA-256 {difference.before_sha256} → {difference.after_sha256}\n{delta}",
        )
    if args.plan_command == "check":
        checked = api.check_plan(args.source, args.review)
        return Response(
            checked.outcome_kind,
            checked.as_dict(),
            f"Plan compiled with {checked.answered} answers, "
            f"{checked.unanswered} unanswered questions, and {checked.declined} declined.",
        )
    raw = args.output == "-"
    if raw and (args.format == "json" or args.replace):
        message = "Raw TOML stdout cannot be combined with --json or --replace."
        raise api.InvalidOption(message)
    selected = args.review if args.plan_command == "format" else args.source
    path = None if raw else Path(args.output)
    api.check_report_destination(path, (selected,), replace=args.replace)
    if args.plan_command == "format":
        template = api.format_plan(args.review)
        result = None
    else:
        result = api.plan(args.source, include_all=args.include_all)
        template = result.template
        if template is None:
            return Response(
                result.outcome_kind,
                {"plan": result.as_dict(), "output": None},
                diagnostic="No plan was written.\n" + render_reports((result.report,)),
            )
    if path is None:
        return Response(api.OutcomeKind.PASSED, raw=template)
    receipt = api.publish_output(
        path, template.encode("utf-8"), "application/toml", replace=args.replace
    )
    if result is None:
        return _file_response(receipt)
    return Response(
        receipt.outcome_kind,
        {"plan": result.as_dict(), "output": receipt.as_dict()},
        _receipt_text(receipt),
    )


def _remediate(args) -> Response:
    result = api.remediate(
        args.source, args.destination, args.plan, dry_run=args.dry_run, replace=args.replace
    )
    return Response(result.outcome_kind, result.as_dict(), render_remediation(result))


def _export(args) -> Response:
    result = api.export(
        args.source,
        args.destination,
        tools=_tools(args),
        replace=args.replace,
        observer=_observer(args),
        native_tools=args.native_tools,
    )
    text = "Wrote PDF: " + terminal_text(result.output)
    if result.failure:
        text += "\n" + terminal_text(result.failure.message)
    return Response(result.outcome_kind, result.as_dict(), text)


def _render_findings(args, reports, outcome, strict) -> str:
    presented = render_reports(
        reports,
        severities=args.severity,
        rules=args.rule,
        limit=args.limit,
        group=args.group,
        width=args.width,
        details=args.details,
    )
    return "\n".join(filter(None, (render_verdict(outcome, strict=strict), presented)))


def _settings(args) -> api.WorkflowSettings:
    names = (
        "profile",
        "pdf_target",
        "warning_policy",
        "timeout",
        "soffice",
        "verapdf",
        "wall_time",
        "evidence_bytes",
    )
    return api.workflow_settings(
        config=args.config,
        environment=os.environ,
        flags={name: getattr(args, name) for name in names},
    )


def _config(args) -> Response:
    settings = _settings(args)
    values = settings.as_dict()
    text = "\n".join(
        f"{name} = {terminal_text(values[name])} ({origin})"
        for name, origin in settings.origins.items()
    )
    return Response(api.OutcomeKind.PASSED, values, text)


def _run(args) -> Response:
    settings = _settings(args)
    try:
        result = api.run(
            args.source,
            args.plan,
            args.output_dir,
            tools=settings.tools,
            profile=settings.profile,
            warning_policy=settings.warning_policy,
            wall_time=settings.wall_time,
            evidence_bytes=settings.evidence_bytes,
            pdf_target=settings.pdf_target,
            private_validator_report=args.private_validator_report,
            observer=_observer(args),
            native_tools=args.native_tools,
        )
    except (
        api.PrivateValidatorReportError,
        api.SealedRunInterruption,
        api.SealedRunSyncFailure,
    ) as error:
        return Response(
            error.outcome.outcome_kind,
            error.outcome.as_dict(),
            render_run(error.record, args.output_dir, output_failure=error.outcome),
            "error: " + terminal_text(str(error)),
        )
    return Response(
        result.outcome_kind,
        {"record": result.as_dict(), "evidence_directory": str(args.output_dir)},
        render_run(result, args.output_dir),
    )


def _batch_preview(args) -> Response:
    if args.resume or args.generate_plans or args.output_dir is not None:
        message = "A batch dry run does not accept resume, plan generation or an output directory."
        raise api.InvalidOption(message)
    preview = api.preview_batch(args.batch_file)
    lines = ["Preview of batch answers. No output written."]
    for item in preview.items:
        lines.append(terminal_text(item.id) + ":")
        if item.failure:
            lines.append(terminal_text(item.failure.message))
        elif item.delta:
            lines.extend(
                map(terminal_text, item.delta.answer_diff.splitlines() or ["No answer changes."])
            )
    return Response(preview.outcome_kind, preview.as_dict(), "\n".join(lines))


def _batch(args) -> Response:
    if args.dry_run:
        return _batch_preview(args)
    if args.output_dir is None:
        message = "Executing or generating plans for a batch requires --output-dir."
        raise api.InvalidOption(message)
    if args.generate_plans:
        if args.resume:
            message = "Bulk planning requires a new output directory."
            raise api.InvalidOption(message)
        product = api.bulk_plan(args.batch_file, args.output_dir)
        text = f"Wrote {len(product.written)} plans. Refused {len(product.refused)} sources."
        if product.failure:
            text += "\n" + terminal_text(product.failure.message)
        return Response(product.outcome_kind, product.as_dict(), text)
    settings = _settings(args)
    result = api.batch(
        args.batch_file,
        args.output_dir,
        tools=settings.tools,
        profile=settings.profile,
        warning_policy=settings.warning_policy,
        wall_time=settings.wall_time,
        evidence_bytes=settings.evidence_bytes,
        pdf_target=settings.pdf_target,
        resume=args.resume,
        observer=_observer(args),
        native_tools=args.native_tools,
    )
    return Response(result.outcome_kind, result.as_dict(), render_batch(result, args.output_dir))


def _evidence(args) -> Response:
    match args.evidence_command:
        case "prepare-review":
            return _file_response(api.prepare_review(args.directory, args.output))
        case "finalize-review":
            receipt = api.finalize_review(args.directory, args.draft, args.output)
            response = _file_response(receipt)
            if not receipt.failure:
                return Response(
                    response.outcome,
                    response.payload,
                    response.text + "\nNext: verify this bundle with the detached final review.",
                )
            return response
        case "prepare-attachment":
            return _file_response(
                api.prepare_attachment(
                    args.directory,
                    args.report,
                    args.output,
                    tool=args.tool,
                    scope=args.scope,
                    privacy=args.privacy,
                )
            )
    external = tuple(args.external_validator) if args.external_validator is not None else None
    result = api.verify_evidence(args.directory, review=args.review, external_validator=external)
    lines = [
        f"Bundle integrity {result.integrity}. Run format {result.run_format}.",
        f"Artifact completeness {result.completeness}. Review binding {result.review_binding}.",
        f"Review assessment {result.review_assessment}. "
        f"Attachment binding {result.attachment_binding}.",
        f"Distribution {result.disposition}. {result.reason}",
        *map(terminal_text, result.problems),
        f"Inspection exit {command_exit(result.outcome_kind)}.",
    ]
    return Response(result.outcome_kind, result.as_dict(), "\n".join(lines))


def _doctor(args) -> Response:
    result = api.doctor(
        tools=_tools(args), observer=_observer(args), native_tools=args.native_tools
    )
    diagnostic = "error: " + terminal_text(result.failure.message) if result.failure else ""
    return Response(result.outcome_kind, result.as_dict(), render_doctor(result), diagnostic)


def _explain(args) -> Response:
    result = api.explain_rule(args.rule_id)
    lines = [f"{result.id} ({result.severity}) {result.title}"]
    lines.extend(f"{item.edition} {item.criterion}. {item.establishes}" for item in result.coverage)
    return Response(api.OutcomeKind.PASSED, result.as_dict(), "\n".join(lines))


def _example(args) -> Response:
    return _file_response(api.copy_example(args.destination))


_HANDLERS: dict[str, Any] = {
    "audit": _audit,
    "plan": _plan,
    "remediate": _remediate,
    "export": _export,
    "compare": _compare,
    "run": _run,
    "batch": _batch,
    "evidence": _evidence,
    "doctor": _doctor,
    "config": _config,
    "explain": _explain,
    "example": _example,
}
