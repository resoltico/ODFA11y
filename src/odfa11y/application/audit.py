# SPDX-License-Identifier: AGPL-3.0-only
"""Capture and inspect each input with tools resolved by the use case."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from odfa11y.application.compare import is_pdf
from odfa11y.application.io_errors import translate_io
from odfa11y.application.native import NativeTools
from odfa11y.application.report_output import (
    ArtifactRepresentation,
    SarifRequest,
    represent_sarif,
    withheld_sarif,
)
from odfa11y.application.tools import Tools
from odfa11y.audit import plan_blockers
from odfa11y.audit.engine import audit_document as audit_odf_document
from odfa11y.audit.package import PackageMeasurements
from odfa11y.audit.validation import check_pdfua
from odfa11y.budget import Cancelled
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import (
    DocumentRefusal,
    Failure,
    InvalidOption,
    IoFailure,
    OdfA11yError,
    PackageError,
    Remedy,
    RemedyAction,
    ToolFailure,
)
from odfa11y.native.tools import NativeLocale, ResolvedTools
from odfa11y.odf import OdfDocument, Use
from odfa11y.odf.detect import is_odf_container
from odfa11y.pdf.audit import inspect_pdf
from odfa11y.pdf.validation import PdfTarget
from odfa11y.progress import ProgressObserver, Step, step
from odfa11y.report import Report, ReportKind, outcome_kind
from odfa11y.report.command import local_failure
from odfa11y.report.sarif import (
    SarifSource,
    SarifSources,
    approve_sarif_source,
    preflight_sarif_root,
)
from odfa11y.rules import registry as rules
from odfa11y.status import OutcomeKind, combine_statuses


def audit_document(
    source: str | Path,
    *,
    schema: bool = False,
    pdf_target: PdfTarget | None = None,
    resolve_validator: Callable[[], ResolvedTools] | None = None,
    native_tools: NativeTools,
    on_progress: ProgressObserver | None = None,
    approved_source: SarifSource | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> Iterator[Report]:
    """Retain completed PDF inspection if a requested validator execution later fails."""
    source = Path(source)
    with (
        step(on_progress, Step.AUDIT_DOCUMENT),
        capture_source(source, checkpoint=checkpoint) as captured,
    ):
        if approved_source is not None:
            approved_source.check_capture(captured.identity)
        if is_pdf(captured.path):
            report = inspect_pdf(
                captured.path, target=pdf_target or PdfTarget.UA1, checkpoint=checkpoint
            ).report
            report.subject = str(source)
            report.sources = (source,)
            yield report
            if pdf_target is not None:
                with step(on_progress, Step.VALIDATE_PDF):
                    if checkpoint is not None:
                        checkpoint()
                    tools = resolve_validator() if resolve_validator is not None else None
                    if tools is None or tools.verapdf is None:
                        message = "A requested PDF target requires a resolved validator."
                        raise ToolFailure(message)
                    report, _ = check_pdfua(
                        captured.path,
                        subject=str(source),
                        tool=tools.verapdf,
                        target=pdf_target,
                        timeout=tools.timeout,
                        validator=native_tools.validate,
                    )
                    report.sources = (source,)
                    yield report
            return
        try:
            document = OdfDocument.open(captured.path)
        except PackageError as error:
            with captured.path.open("rb") as stream:
                prefix = stream.read(4)
            if not prefix.startswith((b"PK", b"<", b"\xef\xbb\xbf")):
                message = "Input is not an OpenDocument or PDF file"
                raise DocumentRefusal(message) from None
            # Corrupt recognized containers keep their diagnostic package audit.
            report = Report(kind=ReportKind.ODF, subject=str(source), _sources=(source,))
            report.raise_(rules.PKG001, str(error))
            yield report
            return
        try:
            document.require(Use.AUDIT)
            recognized = document.kind is not None or is_odf_container(document)
        except PackageError:
            yield audit_odf_document(document, subject=str(source), source=source, schema=schema)
            return
        if not recognized:
            message = "Input is not an OpenDocument or PDF file"
            raise DocumentRefusal(message)
        yield audit_odf_document(document, subject=str(source), source=source, schema=schema)


type CheckState = Literal["completed", "failed", "inapplicable", "unmeasured"]


@dataclass(frozen=True, slots=True)
class AuditCheck:
    """Applicability and execution of one requested supplementary check."""

    check: Literal["odf-schema", "pdf-validation"]
    state: CheckState
    reason: str | None = None

    @property
    def label(self) -> str:
        """Name the requested supplementary check."""
        return {
            "odf-schema": "ODF schema validation",
            "pdf-validation": "PDF conformance validation",
        }[self.check]

    @property
    def state_label(self) -> str:
        """Describe check completion or applicability for display."""
        return {
            "completed": "Completed",
            "failed": "Failed",
            "inapplicable": "Inapplicable",
            "unmeasured": "Unmeasured",
        }[self.state]


def _checks(
    reports: tuple[Report, ...],
    error: OdfA11yError | None,
    *,
    schema: bool,
    target: PdfTarget | None,
    interrupted: bool = False,
) -> tuple[AuditCheck, ...]:
    kind = reports[0].kind if reports else None
    observations = []
    if schema:
        if kind is ReportKind.PDF:
            observations.append(AuditCheck("odf-schema", "inapplicable", "The input is a PDF."))
        elif kind is ReportKind.ODF and any(
            isinstance(fact, PackageMeasurements) and fact.violation_count is not None
            for fact in reports[0].facts
        ):
            observations.append(AuditCheck("odf-schema", "completed"))
        elif error is not None:
            observations.append(AuditCheck("odf-schema", "failed"))
        else:
            observations.append(AuditCheck("odf-schema", "unmeasured", "No schema was measured."))
    if target is not None:
        if kind is ReportKind.ODF:
            observations.append(
                AuditCheck("pdf-validation", "inapplicable", "The input is an OpenDocument.")
            )
        elif any(report.kind is ReportKind.PDF_VALIDATION for report in reports):
            observations.append(AuditCheck("pdf-validation", "completed"))
        elif interrupted:
            observations.append(
                AuditCheck(
                    "pdf-validation",
                    "unmeasured",
                    "Requested PDF conformance validation did not complete before cancellation.",
                )
            )
        else:
            observations.append(AuditCheck("pdf-validation", "failed"))
    return tuple(observations)


@dataclass(frozen=True, slots=True)
class AuditInput:
    """Completed checks survive a later failure for the same physical input."""

    _source: Path
    reports: tuple[Report, ...]
    _error: OdfA11yError | None = field(default=None)
    observations: tuple[AuditCheck, ...] = ()

    @JsonProperty
    def failure(self) -> Failure | None:
        """Return the failure derived from the original error, if inspection was incomplete."""
        return local_failure(self._error.as_record()) if self._error is not None else None

    @property
    def source(self) -> Path:
        """Return the inspected input path."""
        return self._source

    @property
    def error(self) -> OdfA11yError | None:
        """Return an incomplete inspection failure."""
        return self._error

    @JsonProperty
    def plannable(self) -> bool:
        """Whether source inspection established enough structure to prepare questions."""
        return self.error is None and any(
            report.kind is ReportKind.ODF and plan_blockers(report) is None
            for report in self.reports
        )

    @JsonProperty
    def source_name(self) -> str:
        """Return the source filename without its parent directories."""
        return self._source.name


@dataclass(frozen=True, slots=True)
class AuditResult:
    """All independent input outcomes and the effective strict-acceptance status."""

    inputs: tuple[AuditInput, ...]
    strict: bool = False
    schema_version: Literal[4] = field(default=4, init=False)
    representation: ArtifactRepresentation | None = None
    unmeasured_inputs: tuple[str, ...] = ()
    interruption: Failure | None = None

    @property
    def reports(self) -> tuple[Report, ...]:
        """Completed reports in input/check order."""
        return tuple(report for item in self.inputs for report in item.reports)

    @property
    def failures(self) -> tuple[AuditInput, ...]:
        """Inputs whose requested inspection did not complete."""
        return tuple(item for item in self.inputs if item.error is not None)

    @JsonProperty
    def inspection_outcome(self) -> OutcomeKind:
        """Aggregate inspection execution and findings independently of output."""
        statuses = [
            outcome_kind(self.reports, strict=self.strict),
            *(item.error.outcome_kind for item in self.failures if item.error is not None),
        ]
        if self.interruption is not None:
            statuses.append(self.interruption.outcome_kind)
        return combine_statuses(statuses)

    @property
    def inspection_description(self) -> str:
        """Describe the observed inspection independently of delivery."""
        if self.interruption is not None:
            return "Audit was interrupted."
        return {
            OutcomeKind.PASSED: "Audit completed without findings rejected by the selected policy.",
            OutcomeKind.STRICT_WARNINGS: "Strict audit found warnings.",
            OutcomeKind.ERRORS: "Audit found errors or refused input.",
            OutcomeKind.EXECUTION_FAILURE: "One or more requested audits could not complete.",
            OutcomeKind.USAGE_ERROR: "One or more requested audits were refused.",
        }[self.inspection_outcome]

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Include representation preparation and named delivery when requested."""
        if self.representation is None:
            return self.inspection_outcome
        return combine_statuses((self.inspection_outcome, self.representation.outcome_kind))

    @JsonProperty
    def next_action(self) -> Remedy | None:
        """Offer a remedy established by the actual inspection or publication."""
        if self.interruption is not None:
            return None
        if self.representation is not None:
            output = self.representation.output
            if output is not None and output.failure is not None and output.failure.remedy:
                return output.failure.remedy
        for item in self.failures:
            failure = item.failure
            if failure is not None and failure.remedy is not None:
                return failure.remedy
        for item in self.inputs:
            if item.plannable and any(report.decisions for report in item.reports):
                return Remedy(RemedyAction.CREATE_PLAN, str(item.source))
        return None

    def as_dict(self) -> JsonObject:
        """Serialize per-input completion/failure evidence."""
        return record_dict(self)


@translate_io
def audit(
    sources: str | Path | Sequence[str | Path],
    *,
    tools: Tools | None = None,
    schema: bool = False,
    pdf_target: PdfTarget | None = None,
    strict: bool = False,
    sarif: SarifRequest | None = None,
    observer: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> AuditResult:
    """Inspect independent inputs, retaining completed checks through later failures."""
    selected = tuple(map(Path, (sources,) if isinstance(sources, str | Path) else sources))
    if not selected:
        message = "Audit requires at least one source."
        raise InvalidOption(message)
    if pdf_target is not None and not isinstance(pdf_target, PdfTarget):
        message = "Select a supported PDF validation target."
        raise InvalidOption(message)
    try:
        if checkpoint is not None:
            checkpoint()
        if sarif is not None and sarif.output is not None:
            sarif.output.check(selected)
        root = preflight_sarif_root(sarif.source_root) if sarif is not None else None
        operations = (native_tools or NativeTools()).bind(checkpoint)
        inspect = _audit_inspector(
            schema, pdf_target, tools or Tools(), operations, observer, checkpoint=checkpoint
        )
    except Cancelled as error:
        return _stopped_audit(AuditResult((), strict), selected, error, sarif)
    result, approved = _observe_inputs(
        selected,
        root,
        inspect,
        schema=schema,
        target=pdf_target,
        strict=strict,
        checkpoint=checkpoint,
        sarif=sarif,
    )
    if sarif is None or result.interruption is not None:
        return result
    representation = represent_sarif(
        sarif,
        result.reports,
        approved,
        selected,
        result.inspection_outcome,
        inspection_failure=next((item.error for item in result.failures), None),
        checkpoint=checkpoint,
    )
    return replace(result, representation=representation)


def _observe_inputs(
    selected: tuple[Path, ...],
    root: Path | None,
    inspect: Callable[[Path, SarifSource | None], Iterator[Report]],
    *,
    schema: bool,
    target: PdfTarget | None,
    strict: bool,
    checkpoint: Callable[[], None] | None,
    sarif: SarifRequest | None,
) -> tuple[AuditResult, SarifSources]:
    inputs: list[AuditInput] = []
    entries: list[SarifSource] = []
    for source in selected:
        item, approved, stop = _audit_input(
            source, root, inspect, schema, target, checkpoint=checkpoint
        )
        if approved is not None:
            entries.append(approved)
        if stop is not None:
            if item.reports:
                inputs.append(item)
            return (
                _stopped_audit(
                    AuditResult(tuple(inputs), strict), selected[len(inputs) :], stop, sarif
                ),
                SarifSources(tuple(entries)),
            )
        inputs.append(item)
    return AuditResult(tuple(inputs), strict), SarifSources(tuple(entries))


def _stopped_audit(
    result: AuditResult, unmeasured: tuple[Path, ...], error: Cancelled, sarif: SarifRequest | None
) -> AuditResult:
    return replace(
        result,
        interruption=error.as_record(),
        unmeasured_inputs=tuple(map(str, unmeasured)),
        representation=withheld_sarif(sarif) if sarif is not None else None,
    )


def _audit_inspector(
    schema: bool,
    target: PdfTarget | None,
    tools: Tools,
    native_tools: NativeTools,
    observer: ProgressObserver | None,
    *,
    checkpoint: Callable[[], None] | None,
) -> Callable[[Path, SarifSource | None], Iterator[Report]]:
    locale = NativeLocale.capture()
    resolved: ResolvedTools | OdfA11yError | None = None

    def resolve_validator() -> ResolvedTools:
        nonlocal resolved
        if resolved is None:
            try:
                resolved = tools.resolve(verapdf=True, native_tools=native_tools, locale=locale)
            except (OdfA11yError, OSError) as exc:
                resolved = IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
        if isinstance(resolved, OdfA11yError):
            raise resolved.with_traceback(None)
        return resolved

    def inspect(source: Path, approved: SarifSource | None) -> Iterator[Report]:
        return audit_document(
            source,
            schema=schema,
            pdf_target=target,
            resolve_validator=resolve_validator,
            on_progress=observer,
            native_tools=native_tools,
            approved_source=approved,
            checkpoint=checkpoint,
        )

    return inspect


def _audit_input(
    source: Path,
    root: Path | None,
    inspect: Callable[[Path, SarifSource | None], Iterator[Report]],
    schema: bool,
    target: PdfTarget | None,
    *,
    checkpoint: Callable[[], None] | None,
) -> tuple[AuditInput, SarifSource | None, Cancelled | None]:
    reports = []
    error = None
    approved = None
    stop = None
    try:
        if checkpoint is not None:
            checkpoint()
        approved = approve_sarif_source(source, root) if root is not None else None
        reports.extend(inspect(source, approved))
    except Cancelled as cancelled:
        stop = cancelled
    except (OdfA11yError, OSError) as exc:
        error = IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
    kept = tuple(reports)
    observations = _checks(kept, error, schema=schema, target=target, interrupted=stop is not None)
    return AuditInput(source, kept, error, observations), approved, stop
