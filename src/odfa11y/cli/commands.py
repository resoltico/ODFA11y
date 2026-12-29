# SPDX-License-Identifier: AGPL-3.0-only
"""Adapt command arguments to the nine use cases and render their typed results."""

import argparse
import os
import sys
from collections.abc import Callable

import odfa11y as api

from . import writer
from .exit_codes import command_exit
from .parser import ArgumentFailure, build_parser
from .progress import progress_callback
from .text import (
    audit_next_step,
    remedy_hint,
    render_batch,
    render_doctor,
    render_remediation,
    render_reports,
    render_run,
    render_verdict,
    terminal_text,
)


def main(argv: list[str] | None = None, *, native_tools: api.NativeTools | None = None) -> int:
    parser = build_parser()
    selected = sys.argv[1:] if argv is None else argv
    if not selected:
        writer.err(parser.format_help(), end="")
        parser.exit(command_exit(api.OutcomeKind.USAGE_ERROR))
    try:
        args = parser.parse_args(selected)
    except ArgumentFailure as error:
        mode = parser.mode_for(selected)
        if mode in {"json", "sarif"}:
            try:
                return command_exit(
                    _failure(argparse.Namespace(format=mode), api.InvalidOption(error.message))
                )
            except BrokenPipeError:
                return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
        error.parser.print_usage(sys.stderr)
        error.parser.exit(
            command_exit(api.OutcomeKind.USAGE_ERROR),
            f"{error.parser.prog}: error: {terminal_text(error.message)}\n",
        )
    args.native_tools = native_tools
    args.format = getattr(args, "format", "text")
    handlers: dict[str, Callable[[argparse.Namespace], api.OutcomeKind]] = {
        "audit": _audit,
        "plan": _plan,
        "remediate": _remediate,
        "export": _export,
        "compare": _compare,
        "run": _run,
        "batch": _batch,
        "verify-evidence": _verify_evidence,
        "doctor": _doctor,
        "config": _config,
        "explain": _explain,
    }
    try:
        return command_exit(handlers[args.command](args))
    except KeyboardInterrupt:
        return command_exit(_failure(args, api.OdfA11yError("Command interrupted.")))
    except BrokenPipeError:
        return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
    except OSError as error:
        return command_exit(_failure(args, api.IoFailure.from_oserror(error)))
    except api.OdfA11yError as error:
        return command_exit(_failure(args, error))


def _failure(args, error) -> api.OutcomeKind:
    if args.format == "json":
        invocation = api.invocation_failure(error)
        failure = invocation.error
        writer.out(api.render_json(invocation.as_dict()))
    elif args.format == "sarif":
        failure = api.sarif_failure(error)
        writer.out(
            api.render_json(
                api.InvocationFailure(failure).as_sarif(
                    exit_code=command_exit(failure.outcome_kind)
                )
            )
        )
    else:
        failure = error.as_record()
    writer.err("error: " + terminal_text(failure.message))
    for problem in failure.problems:
        writer.err("  - " + terminal_text(problem))
    if failure.details:
        writer.err(terminal_text(failure.details))
    if failure.remedy:
        writer.err(remedy_hint(failure.remedy))
    return failure.outcome_kind


def _tools(args) -> api.Tools:
    return api.Tools(
        soffice=getattr(args, "soffice", None),
        verapdf=getattr(args, "verapdf", None),
        timeout=args.timeout,
    )


def _sarif(args) -> api.SarifOptions | None:
    return api.SarifOptions(args.source_root) if args.format == "sarif" else None


def _audit(args) -> api.OutcomeKind:
    inputs = tuple(args.sources)
    api.check_report_destination(args.output, inputs, replace=args.replace)
    options = _sarif(args)
    result = api.audit(
        args.sources,
        tools=_tools(args),
        schema=args.schema,
        pdf_target=args.pdf_target,
        strict=args.strict,
        sarif=options,
        observer=None if args.quiet else progress_callback(args.format),
        native_tools=args.native_tools,
    )
    if options is None:
        for item in result.failures:
            writer.err(
                f"error: Cannot audit {terminal_text(item.source)}: {terminal_text(item.error)}"
            )
    if args.format == "json":
        text = api.render_json(result.as_dict())
    elif options:
        text = api.render_json(result.as_sarif())
    else:
        text = _render_findings(args, result.reports, result.outcome_kind, result.strict)
        if hint := audit_next_step(result):
            text += "\n" + hint
    _report_output(args, text, inputs)
    return result.outcome_kind


def _plan(args) -> api.OutcomeKind:
    if args.plan_command == "format":
        formatted = api.format_plan(args.review, destination=args.output, replace=args.replace)
        if args.output is None:
            writer.out(formatted, end="")
        return api.OutcomeKind.PASSED
    if args.plan_command == "diff":
        difference = api.diff_plans(args.before, args.after)
        if args.format == "json":
            writer.out(api.render_json(difference.as_dict()))
        else:
            writer.out(f"Source SHA-256 {difference.before_sha256} → {difference.after_sha256}")
            lines = difference.answer_diff.splitlines()
            writer.out("\n".join(map(terminal_text, lines)) if lines else "No answer changes.")
        return api.OutcomeKind.PASSED
    if args.plan_command == "check":
        checked = api.check_plan(args.source, args.review)
        if args.format == "json":
            writer.out(api.render_json(checked.as_dict()))
        else:
            writer.out(
                f"Plan compiled with {checked.answered} answers "
                f"{checked.unanswered} unanswered questions, and {checked.declined} declined."
            )
        return checked.outcome_kind
    result = api.plan(
        args.source, include_all=args.include_all, destination=args.output, replace=args.replace
    )
    if args.format == "json":
        writer.out(api.render_json(result.as_dict()))
    elif result.template is not None:
        if args.output is None:
            writer.out(result.template, end="")
    else:
        writer.err("No plan: source inspection could not establish a reviewable document.")
        writer.err(render_reports((result.report,)))
        writer.err(render_verdict(result.outcome_kind))
    return result.outcome_kind


def _remediate(args) -> api.OutcomeKind:
    result = api.remediate(
        args.source, args.destination, args.plan, dry_run=args.dry_run, replace=args.replace
    )
    writer.out(
        api.render_json(result.as_dict()) if args.format == "json" else render_remediation(result)
    )
    return result.outcome_kind


def _export(args) -> api.OutcomeKind:
    result = api.export(
        args.source,
        args.destination,
        tools=_tools(args),
        replace=args.replace,
        observer=progress_callback(args.format),
        native_tools=args.native_tools,
    )
    if args.format == "json":
        writer.out(api.render_json(result.as_dict()))
    else:
        writer.out("Wrote PDF: " + terminal_text(result.output))
        writer.out(render_verdict(result.outcome_kind))
    return result.outcome_kind


def _compare(args) -> api.OutcomeKind:
    inputs = tuple(value for value in (args.source, args.candidate, args.plan) if value is not None)
    api.check_report_destination(args.output, inputs, replace=args.replace, diff_dir=args.diff_dir)
    options = _sarif(args)
    result = api.compare(
        args.source,
        args.candidate,
        tools=_tools(args),
        plan=args.plan,
        diff_dir=args.diff_dir,
        strict=args.strict,
        sarif=options,
        observer=None if args.quiet else progress_callback(args.format),
        native_tools=args.native_tools,
    )
    if args.format == "json":
        text = api.render_json(result.as_dict())
    elif options:
        text = api.render_json(result.as_sarif())
    else:
        text = _render_findings(args, (result.report,), result.outcome_kind, result.strict)
    _report_output(args, text, inputs)
    return result.outcome_kind


def _report_output(args, text, inputs) -> None:
    if args.output is None:
        writer.out(text)
    else:
        api.write_report(args.output, text, inputs, replace=args.replace)


def _render_findings(args, reports, status, strict) -> str:
    presented = render_reports(
        reports,
        severities=args.severity,
        rules=args.rule,
        limit=args.limit,
        group=args.group,
        width=args.width,
    )
    return "\n".join(filter(None, (presented, render_verdict(status, strict=strict))))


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


def _config(args) -> api.OutcomeKind:
    settings = _settings(args)
    if args.format == "json":
        writer.out(api.render_json(settings.as_dict()))
    else:
        values = settings.as_dict()
        for name, origin in settings.origins.items():
            writer.out(f"{name} = {terminal_text(values[name])} ({origin})")
    return api.OutcomeKind.PASSED


def _run(args) -> api.OutcomeKind:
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
            observer=None if args.quiet else progress_callback(args.format),
            native_tools=args.native_tools,
        )
    except (api.PrivateValidatorReportError, api.SealedRunInterruption) as error:
        writer.out(
            api.render_json(error.outcome.as_dict())
            if args.format == "json"
            else render_run(error.record, args.output_dir, output_failure=error.outcome)
        )
        writer.err("error: " + terminal_text(str(error)))
        return error.outcome.outcome_kind
    writer.out(
        api.render_json(result.as_dict())
        if args.format == "json"
        else render_run(result, args.output_dir)
    )
    return result.outcome_kind


def _batch_preview(args) -> api.OutcomeKind:
    if args.resume or args.generate_plans or args.output_dir is not None:
        message = "A batch dry run does not accept resume, plan generation or an output directory."
        raise api.InvalidOption(message)
    preview = api.preview_batch(args.batch_file)
    if args.format == "json":
        writer.out(api.render_json(preview.as_dict()))
    else:
        for item in preview.items:
            writer.out(f"{terminal_text(item.id)}:")
            if item.failure:
                writer.out(terminal_text(item.failure.message))
            elif item.delta:
                lines = item.delta.answer_diff.splitlines()
                writer.out("\n".join(map(terminal_text, lines)) if lines else "No answer changes.")
    return preview.outcome_kind


def _batch(args) -> api.OutcomeKind:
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
        if args.format == "json":
            writer.out(api.render_json(product.as_dict()))
        else:
            writer.out(
                f"Wrote {len(product.written)} plans. Refused {len(product.refused)} sources."
            )
        return product.outcome_kind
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
        observer=None if args.quiet else progress_callback(args.format),
        native_tools=args.native_tools,
    )
    writer.out(
        api.render_json(result.as_dict())
        if args.format == "json"
        else render_batch(result, args.output_dir)
    )
    return result.outcome_kind


def _verify_evidence(args) -> api.OutcomeKind:
    external = None
    if args.external_validator is not None:
        declaration, report = args.external_validator
        external = (declaration, report)
    result = api.verify_evidence(args.directory, review=args.review, external_validator=external)
    if args.format == "json":
        writer.out(api.render_json(result.as_dict()))
    else:
        writer.out("\n".join(terminal_text(problem) for problem in result.problems))
        writer.out(f"File integrity {result.integrity}. Run format {result.run_format}.")
        writer.out(
            f"Artifact completeness {result.completeness}. Review binding {result.review_binding}."
        )
        writer.out(f"Reviewer identity {result.reviewer_identity}.")
        writer.out(f"Distribution {result.disposition}. {result.reason}")
        writer.out(render_verdict(result.outcome_kind))
    return result.outcome_kind


def _doctor(args) -> api.OutcomeKind:
    result = api.doctor(
        tools=_tools(args), observer=progress_callback(args.format), native_tools=args.native_tools
    )
    writer.out(
        api.render_json(result.as_dict()) if args.format == "json" else render_doctor(result)
    )
    if result.failure:
        writer.err("error: " + terminal_text(result.failure.message))
    return result.outcome_kind


def _explain(args) -> api.OutcomeKind:
    result = api.explain_rule(args.rule_id)
    if args.format == "json":
        writer.out(api.render_json(result.as_dict()))
    else:
        writer.out(f"{result.id} ({result.severity}) {result.title}")
        for item in result.coverage:
            writer.out(f"{item.edition} {item.criterion}. {item.establishes}")
    return api.OutcomeKind.PASSED
