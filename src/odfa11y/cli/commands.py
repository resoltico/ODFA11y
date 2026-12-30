# SPDX-License-Identifier: AGPL-3.0-only
"""Bind canonical parser arguments and return one response per invocation."""

import argparse
import os
import sys
from pathlib import Path

from odfa11y import api

from . import writer
from .exit_codes import command_exit
from .parser import CLI_CONTRACT, ArgumentFailure, DisplayRequest, build_parser
from .progress import progress_callback
from .text import (
    remedy_hint,
    render_batch,
    render_doctor,
    render_remediation,
    render_reports,
    render_run,
    terminal_text,
)
from .transport import (
    Publications,
    Response,
    envelope,
    human_notice,
    internal_error,
    invocation_error,
    result_facts,
    write_version,
)


def main(
    argv: list[str] | None = None,
    *,
    native_tools: api.NativeTools | None = None,
    process_owned: bool = False,
    cancel: api.CancelRequest | None = None,
) -> int:
    supplied = sys.argv[1:] if argv is None else argv
    try:
        with writer.delivery(process_owned=process_owned, cancel=cancel):
            return _dispatch(supplied, native_tools, cancel=cancel)
    except writer.OutputUnavailable, KeyboardInterrupt:
        return command_exit(api.OutcomeKind.EXECUTION_FAILURE)


def _dispatch(supplied, native_tools, *, cancel: api.CancelRequest | None) -> int:
    machine = supplied[:1] == ["--json"]
    command = None
    width = None
    if not supplied:
        return human_notice(
            api.OutcomeKind.USAGE_ERROR, lambda: build_parser().format_help(), stderr=True
        )
    try:
        args = _parse(supplied, machine=machine)
        args.native_tools = native_tools
        args.format = "json" if machine else "text"
        selected = args._selected_parser
        command = selected.scope
        width = getattr(args, "width", None)
        _validate_view(args, machine=machine)
        args.checkpoint = _begin_operation(cancel)
        response = selected.leaf.execute(args)
    except DisplayRequest as request:
        return _display(request, machine=machine)
    except ArgumentFailure as error:
        return invocation_error(
            api.InvalidOption(error.message),
            machine=machine,
            command=error.parser.scope,
            usage=error.parser.format_usage,
            width=error.width,
        )
    except KeyboardInterrupt:
        error = api.OdfA11yError("Command interrupted.")
        return invocation_error(error, machine=machine, command=command, width=width)
    except writer.OutputUnavailable:
        raise
    except OSError as error:
        return invocation_error(
            api.IoFailure.from_oserror(error), machine=machine, command=command, width=width
        )
    except api.OdfA11yError as error:
        return invocation_error(error, machine=machine, command=command, width=width)
    except Exception:
        if not machine:
            raise
        return internal_error(command)
    return response.write(machine=machine, command=command, width=width)


def _begin_operation(cancel: api.CancelRequest | None):
    if cancel is not None:
        cancel.check()
        return cancel.check
    return None


def _validate_view(args, *, machine: bool) -> None:
    if machine and getattr(args, "quiet", False):
        message = "--quiet requires human text output."
        raise api.InvalidOption(message)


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
        if not write_version():
            return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
    elif request.version:
        return human_notice(
            api.OutcomeKind.PASSED, lambda: f"odfa11y {api.__version__} ({CLI_CONTRACT})"
        )
    elif machine:
        parser = request.parser
        if not envelope(
            "help",
            lambda: {"text": parser.format_help(), "descriptor": parser.descriptor()},
            command=parser.scope,
        ):
            return command_exit(api.OutcomeKind.EXECUTION_FAILURE)
    else:
        return human_notice(api.OutcomeKind.PASSED, request.parser.format_help, width=request.width)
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


def _tools(args) -> api.Tools:
    return api.Tools(
        soffice=getattr(args, "soffice", None),
        verapdf=getattr(args, "verapdf", None),
        timeout=args.timeout,
    )


def _observer(args):
    return (
        None
        if args.format == "json"
        or getattr(args, "quiet", False)
        or getattr(args, "sarif", None) == "-"
        else progress_callback(args.format, width=getattr(args, "width", None))
    )


def _report_request(args) -> api.SarifRequest | None:
    sarif = args.sarif
    if (args.source_root is None) != (sarif is None):
        message = "Select --source-root together with --sarif."
        raise api.InvalidOption(message)
    if sarif == "-" and args.format == "json":
        message = "Raw SARIF stdout cannot be combined with --json."
        raise api.InvalidOption(message)
    if (args.format == "json" or sarif == "-") and any(
        getattr(args, option) is not None and getattr(args, option) is not False
        for option in ("details", "width", "severity", "rule", "group", "limit", "quiet")
    ):
        message = "Details, width, finding filters and --quiet require human text output."
        raise api.InvalidOption(message)
    for rule in args.rule or ():
        api.explain_rule(rule)
    if args.replace and sarif in {None, "-"}:
        message = "Report replacement requires a named SARIF output."
        raise api.InvalidOption(message)
    if sarif is None:
        return None
    target = None if sarif == "-" else api.FileTarget(Path(sarif), replace=args.replace)
    return api.SarifRequest(args.source_root, output=target, exit_code=command_exit)


def _audit(args) -> Response:
    result = api.audit(
        args.sources,
        tools=_tools(args),
        schema=args.schema,
        pdf_target=args.pdf_target,
        strict=args.strict,
        sarif=_report_request(args),
        observer=_observer(args),
        native_tools=args.native_tools,
        checkpoint=args.checkpoint,
    )
    return _finding_response(args, result)


def _compare(args) -> Response:
    result = api.compare(
        args.source,
        args.candidate,
        tools=_tools(args),
        plan=args.plan,
        diff_dir=args.diff_dir,
        strict=args.strict,
        sarif=_report_request(args),
        observer=_observer(args),
        native_tools=args.native_tools,
        checkpoint=args.checkpoint,
    )
    return _finding_response(args, result)


def _finding_response(args, result: api.AuditResult | api.ComparisonResult) -> Response:
    artifact = result.representation
    publications = (
        result.publications
        if isinstance(result, api.ComparisonResult)
        else {
            "sarif": artifact.commit_observation
            if artifact
            else api.CommitObservation.NOT_REQUESTED
        }
    )
    if args.sarif == "-":
        payload = artifact.payload if artifact is not None else None
        return Response(
            result.outcome_kind,
            diagnostic=lambda: _raw_report_diagnostic(result, has_payload=bool(payload)),
            raw=payload or b"",
            publications=publications,
        )
    return Response(
        result.outcome_kind,
        result.as_dict,
        lambda: _render_findings(args, result),
        lambda: _findings_diagnostic(result, details=args.details),
        publications=publications,
    )


def _raw_report_diagnostic(
    result: api.AuditResult | api.ComparisonResult, *, has_payload: bool
) -> str:
    if not has_payload:
        return _findings_diagnostic(result)
    if not isinstance(result, api.ComparisonResult):
        return ""
    # The SARIF invocation already owns inspection and representation diagnostics.
    lines = _output_diagnostics(None, result.difference_output, result.secondary_failure)
    if lines and result.next_action:
        lines.append(remedy_hint(result.next_action))
    return "\n".join(lines)


def _diagnostic(
    failure: api.Failure, *, subject: str | None = None, show_action: bool = True
) -> str:
    label = f"{terminal_text(subject)}: " if subject else ""
    lines = ["error: " + label + terminal_text(failure.message)]
    lines.extend("  - " + terminal_text(problem) for problem in failure.problems)
    if failure.details:
        lines.append(terminal_text(failure.details))
    if show_action and failure.remedy:
        lines.append(remedy_hint(failure.remedy))
    return "\n".join(lines)


def _findings_diagnostic(
    result: api.AuditResult | api.ComparisonResult, *, details: bool = False
) -> str:
    lines = []
    if isinstance(result, api.AuditResult):
        for item in result.inputs:
            if failure := _audit_item_diagnostic(item, details=details):
                lines.append(_diagnostic(failure, subject=str(item.source), show_action=False))
        if result.interruption is not None:
            lines.append(_diagnostic(result.interruption, show_action=False))
            lines.extend(
                f"Unmeasured input: {terminal_text(source)}" for source in result.unmeasured_inputs
            )
            if (
                result.representation is not None
                and result.representation.commit_observation is api.CommitObservation.UNPUBLISHED
            ):
                lines.append("The named SARIF report was not written.")
    elif failure := result.diagnostic if details else result.failure:
        lines.append(_diagnostic(failure, show_action=False))
    if isinstance(result, api.ComparisonResult):
        lines.extend(
            _output_diagnostics(
                result.representation, result.difference_output, result.secondary_failure
            )
        )
    else:
        lines.extend(_output_diagnostics(result.representation))
    return "\n".join(lines)


def _output_diagnostics(
    artifact: api.ArtifactRepresentation | None,
    differences: api.OutputReceipt | None = None,
    cleanup: api.Failure | None = None,
) -> list[str]:
    receipt = artifact.output if artifact else None
    failures = (
        (None, artifact.failure) if artifact else (None, None),
        (receipt.media_label, receipt.failure) if receipt else (None, None),
        (differences.media_label, differences.failure) if differences else (None, None),
        (None, cleanup),
    )
    return [
        _diagnostic(failure, subject=subject, show_action=False)
        for subject, failure in failures
        if failure is not None
    ]


def _audit_item_diagnostic(item: api.AuditInput, *, details: bool) -> api.Failure | None:
    if details and item.error is not None:
        return item.error.as_record()
    return item.failure


def _receipt_text(receipt: api.OutputReceipt) -> str:
    path = terminal_text(receipt.destination)
    if receipt.failure:
        return f"Output {receipt.state}: {path}"
    return f"Wrote {receipt.media_label} to {path}."


def _commit(receipt: api.OutputReceipt | None, *, requested: bool = True) -> api.CommitObservation:
    if receipt is not None:
        return receipt.commit_observation
    return api.CommitObservation.UNPUBLISHED if requested else api.CommitObservation.NOT_REQUESTED


def _file_response(receipt: api.OutputReceipt) -> Response:
    return Response(
        receipt.outcome_kind,
        receipt.as_dict,
        lambda: _receipt_text(receipt),
        lambda: _diagnostic(receipt.failure) if receipt.failure else "",
        publications={"output": _commit(receipt)},
    )


def _plan_target(args) -> api.FileTarget | None:
    if args.output == "-":
        if args.format == "json" or args.replace:
            message = "Raw TOML stdout cannot be combined with --json or --replace."
            raise api.InvalidOption(message)
        return None
    return api.FileTarget(Path(args.output), replace=args.replace)


def _plan_create(args) -> Response:
    target = _plan_target(args)
    result = api.plan(
        args.source, include_all=args.include_all, output=target, checkpoint=args.checkpoint
    )
    return _plan_response(result, report=result.report, raw=target is None)


def _plan_format(args) -> Response:
    target = _plan_target(args)
    result = api.format_plan(args.review, output=target, checkpoint=args.checkpoint)
    return _plan_response(result, raw=target is None)


def _plan_response(
    result: api.PlanResult | api.FormattedPlan, *, raw: bool, report: api.Report | None = None
) -> Response:
    artifact = result.representation
    receipt = artifact.output if artifact else None

    def diagnostic() -> str:
        if artifact and artifact.failure:
            return _diagnostic(artifact.failure)
        if receipt and receipt.failure:
            return _diagnostic(receipt.failure)
        if report is not None and artifact is None:
            return "No plan was written.\n" + render_reports((report,))
        return ""

    return Response(
        result.outcome_kind,
        result.as_dict,
        text=lambda: _receipt_text(receipt) if receipt else "No plan written.",
        diagnostic=diagnostic,
        raw=(artifact.payload or b"") if raw and artifact else b"" if raw else None,
        publications={"plan": _commit(receipt, requested=not raw)},
    )


def _plan_diff(args) -> Response:
    difference = api.diff_plans(args.before, args.after, checkpoint=args.checkpoint)
    return Response(
        difference.outcome_kind, difference.as_dict, lambda: _render_plan_diff(difference)
    )


def _plan_check(args) -> Response:
    checked = api.check_plan(args.source, args.review, checkpoint=args.checkpoint)
    return Response(
        checked.outcome_kind,
        checked.as_dict,
        lambda: (
            f"Plan compiled with {checked.answered} answers, "
            f"{checked.unanswered} unanswered questions, and {checked.declined} declined."
        ),
    )


def _remediate_preview(args) -> Response:
    return _remediation_response(
        api.preview_remediation(args.source, args.plan, checkpoint=args.checkpoint)
    )


def _remediate_publish(args) -> Response:
    target = api.FileTarget(args.output, replace=args.replace)
    return _remediation_response(
        api.publish_remediation(args.source, args.plan, output=target, checkpoint=args.checkpoint)
    )


def _remediation_response(result: api.RemediationResult) -> Response:
    return Response(
        result.outcome_kind,
        result.as_dict,
        lambda: render_remediation(result),
        publications={
            "candidate": _commit(None, requested=result.intent != "preview")
            if not result.published
            else api.CommitObservation.COMMITTED
        },
    )


def _export(args) -> Response:
    result = api.export(
        args.source,
        args.destination,
        tools=_tools(args),
        replace=args.replace,
        observer=_observer(args),
        native_tools=args.native_tools,
        checkpoint=args.checkpoint,
    )
    return Response(
        result.outcome_kind,
        result.as_dict,
        lambda: _render_export(result),
        publications={"pdf": api.CommitObservation.COMMITTED},
    )


def _render_export(result: api.ExportResult) -> str:
    text = "Wrote PDF: " + terminal_text(result.output)
    if result.failure:
        text += "\n" + terminal_text(result.failure.message)
    return text


def _render_plan_diff(difference: api.PlanDiff) -> str:
    lines = difference.answer_diff.splitlines()
    delta = "\n".join(map(terminal_text, lines)) if lines else "No answer changes."
    return f"Source SHA-256 {difference.before_sha256} → {difference.after_sha256}\n{delta}"


def _render_findings(args, result: api.AuditResult | api.ComparisonResult) -> str:
    if isinstance(result, api.AuditResult):
        reports = result.reports
    else:
        reports = (result.report,) if result.report else ()
    presented = render_reports(
        reports,
        severities=args.severity,
        rules=args.rule,
        limit=args.limit,
        group=args.group,
        details=args.details,
    )
    verdict = result.inspection_description.removesuffix(".")
    lines = [f"{verdict} (exit {command_exit(result.inspection_outcome)}).", presented]
    if isinstance(result, api.AuditResult):
        lines.extend(
            f"{terminal_text(item.source)} · {observation.label}: {observation.state_label}"
            + (f". {observation.reason}" if observation.reason else "")
            for item in result.inputs
            for observation in item.observations
        )
    if (artifact := result.representation) and artifact.output:
        lines.append(_receipt_text(artifact.output))
    if isinstance(result, api.ComparisonResult):
        if result.difference_output:
            lines.append(_receipt_text(result.difference_output))
        elif result.difference_state is api.CommitObservation.NO_IMAGES:
            lines.append("The comparison produced no difference images.")
    if result.outcome_kind != result.inspection_outcome:
        lines.append(f"Command exit {command_exit(result.outcome_kind)}.")
    if result.next_action:
        lines.append(remedy_hint(result.next_action))
    return "\n".join(filter(None, lines))


def _settings(args) -> api.WorkflowSettings:
    return api.workflow_settings(
        config=args.config,
        environment=os.environ,
        flags={option.id: getattr(args, option.id) for option in api.WORKFLOW_OPTIONS},
    )


def _config(args) -> Response:
    settings = _settings(args)

    def render() -> str:
        values = settings.as_dict()
        applicability = settings.applicability
        return "\n".join(
            f"{name} = {terminal_text(values[name])} ({origin}). "
            + " ".join(
                filter(None, (applicability[name].state.meaning, applicability[name].reason))
            )
            for name, origin in settings.origins.items()
        )

    return Response(api.OutcomeKind.PASSED, settings.as_dict, render)


def _run(args) -> Response:
    settings = _settings(args)
    try:
        result = api.run(
            args.source,
            args.plan,
            args.output_dir,
            settings=settings,
            private_validator_report=args.private_validator_report,
            observer=_observer(args),
            native_tools=args.native_tools,
            checkpoint=args.checkpoint,
        )
    except (api.SealedRunOutputError, api.SealedRunInterruption) as error:
        return Response(
            error.outcome.outcome_kind,
            error.outcome.as_dict,
            lambda error=error: render_run(
                error.record, args.output_dir, output_failure=error.outcome
            ),
            lambda error=error: "error: " + terminal_text(str(error)),
            publications=_run_publications(
                args,
                error.requested_private_commit
                if isinstance(error, api.SealedRunInterruption)
                else error.outcome.requested_private_commit,
            ),
        )
    return Response(
        result.outcome_kind,
        lambda: {
            "record": result_facts(result.as_dict()),
            "evidence_directory": str(args.output_dir),
        },
        lambda: render_run(result, args.output_dir),
        publications=_run_publications(args),
    )


def _run_publications(
    args, private: api.CommitObservation = api.CommitObservation.COMMITTED
) -> Publications:
    if args.private_validator_report is None:
        private = api.CommitObservation.NOT_REQUESTED
    return {"evidence": api.CommitObservation.COMMITTED, "private-validator-report": private}


def _batch_preview(args) -> Response:
    preview = api.preview_batch(args.batch_file, checkpoint=args.checkpoint)
    return Response(preview.outcome_kind, preview.as_dict, lambda: _render_batch_preview(preview))


def _render_batch_preview(preview: api.BatchPreview) -> str:
    lines = ["Preview of batch answers. No output written."]
    for item in preview.items:
        lines.append(terminal_text(item.id) + ":")
        if item.failure:
            lines.append(terminal_text(item.failure.message))
        elif item.delta:
            lines.extend(
                map(terminal_text, item.delta.answer_diff.splitlines() or ["No answer changes."])
            )
    return "\n".join(lines)


def _batch_generate_plans(args) -> Response:
    product = api.bulk_plan(args.batch_file, args.output_dir, checkpoint=args.checkpoint)
    return Response(
        product.outcome_kind,
        product.as_dict,
        lambda: _render_bulk_plan(product),
        publications={"plans": product.commit_observation},
    )


def _batch(args) -> Response:
    settings = _settings(args)
    result = api.batch(
        args.batch_file,
        args.output_dir,
        settings=settings,
        resume=args.resume,
        observer=_observer(args),
        native_tools=args.native_tools,
        checkpoint=args.checkpoint,
    )
    return Response(
        result.outcome_kind,
        result.as_dict,
        lambda: render_batch(result, args.output_dir),
        publications=result.publications,
    )


def _render_bulk_plan(product: api.BulkPlan) -> str:
    text = f"Wrote {len(product.written)} plans. Refused {len(product.refused)} sources."
    if product.failure:
        text += "\n" + terminal_text(product.failure.message)
    return text


def _prepare_review(args) -> Response:
    return _file_response(
        api.prepare_review(args.directory, args.output, checkpoint=args.checkpoint)
    )


def _finalize_review(args) -> Response:
    return _file_response(
        api.finalize_review(args.directory, args.draft, args.output, checkpoint=args.checkpoint)
    )


def _prepare_attachment(args) -> Response:
    return _file_response(
        api.prepare_attachment(
            args.directory,
            args.report,
            args.output,
            tool=args.tool,
            scope=args.scope,
            privacy=args.privacy,
            checkpoint=args.checkpoint,
        )
    )


def _verify(args) -> Response:
    external = tuple(args.external_validator) if args.external_validator is not None else None
    result = api.verify_evidence(
        args.directory, review=args.review, external_validator=external, checkpoint=args.checkpoint
    )
    return Response(result.outcome_kind, result.as_dict, lambda: _render_verification(result))


def _render_verification(result: api.VerificationResult) -> str:
    lines = [
        f"Distribution {result.disposition}. {result.reason}",
        f"Bundle integrity {result.integrity}. Run format {result.run_format}.",
        f"Artifact completeness {result.completeness}. Review binding {result.review_binding}.",
        f"Review assessment {result.review_assessment}. "
        f"Attachment binding {result.attachment_binding}.",
    ]
    if result.remedy:
        lines.append(remedy_hint(result.remedy))
    lines.extend(terminal_text(problem) for problem in result.problems if problem != result.reason)
    for problem in result.detached_problems:
        lines.extend("  - " + terminal_text(detail) for detail in problem.details)
        if problem.action and (result.remedy is None or problem.action != result.remedy.detail):
            lines.append("Next: " + terminal_text(problem.action))
    lines.append(f"Inspection exit {command_exit(result.outcome_kind)}.")
    return "\n".join(lines)


def _doctor(args) -> Response:
    result = api.doctor(
        tools=_tools(args),
        observer=_observer(args),
        native_tools=args.native_tools,
        checkpoint=args.checkpoint,
    )
    return Response(
        result.outcome_kind,
        result.as_dict,
        lambda: render_doctor(result),
        lambda: "error: " + terminal_text(result.failure.message) if result.failure else "",
    )


def _explain(args) -> Response:
    result = api.explain_rule(args.rule_id)

    def format_explanation() -> str:
        lines = [f"{result.id} ({result.severity}) {result.title}"]
        lines.extend(
            f"{item.edition} {item.criterion}. {item.establishes}" for item in result.coverage
        )
        return "\n".join(lines)

    return Response(api.OutcomeKind.PASSED, result.as_dict, format_explanation)


def _example(args) -> Response:
    return _file_response(api.copy_example(args.destination, checkpoint=args.checkpoint))
