# SPDX-License-Identifier: AGPL-3.0-only
"""Compare original ODF/PDF documents through temporary native renders when needed."""

import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import OutputReceipt, observe_publication, translate_io
from odfa11y.application.native import NativeTools
from odfa11y.application.report_output import (
    SARIF_MEDIA_TYPE,
    ArtifactRepresentation,
    SarifRequest,
    represent_sarif,
)
from odfa11y.application.tools import Tools
from odfa11y.audit.export import acquire_export, native_export_settings
from odfa11y.budget import Cancelled
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, record_dict
from odfa11y.errors import (
    Failure,
    InvalidOption,
    IoFailure,
    OdfA11yError,
    PackageError,
    Remedy,
    RemedyAction,
)
from odfa11y.odf import OdfDocument
from odfa11y.pdf.fidelity import compare_pdfs
from odfa11y.plans import Pagination, Plan
from odfa11y.progress import ProgressObserver, Step, step
from odfa11y.publish import (
    publish_directory,
    require_empty_directory,
    staging_sibling,
)
from odfa11y.remediate.catalogue import load_plan
from odfa11y.report import Report, outcome_kind
from odfa11y.report.command import local_failure
from odfa11y.report.sarif import SarifSources, preflight_sarif
from odfa11y.status import CommitObservation, OutcomeKind, combine_statuses
lazy from odfa11y.plans import FidelityPolicy

PDF_MAGIC = b"%PDF"


def is_pdf(path: Path) -> bool:
    """Sniff four bytes from a regular input with a nonblocking descriptor."""
    if not stat.S_ISREG(path.stat().st_mode):
        msg = f"Input {path} must be a regular file (ordinary file aliases are supported)"
        raise PackageError(msg)
    descriptor = os.open(
        path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            msg = f"Input {path} must be a regular file"
            raise PackageError(msg)
        return os.read(descriptor, len(PDF_MAGIC)) == PDF_MAGIC
    finally:
        os.close(descriptor)


def compare_documents(
    source: str | Path,
    candidate: str | Path,
    policy: FidelityPolicy,
    diff_dir: str | Path | None = None,
    tools: Tools | None = None,
    *,
    on_progress: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    approved: SarifSources | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> Report:
    """Capture each input once and render ODF inputs with one resolved LibreOffice."""
    operations = (native_tools or NativeTools()).bind(checkpoint)
    source, candidate = Path(source), Path(candidate)
    with (
        capture_source(source, checkpoint=checkpoint) as left,
        capture_source(candidate, checkpoint=checkpoint) as right,
        tempfile.TemporaryDirectory(prefix="odfa11y-compare-") as scratch,
    ):
        work = Path(scratch)
        if approved is not None:
            approved.source(source).check_capture(left.identity)
            approved.source(candidate).check_capture(right.identity)
        documents = tuple(
            None if is_pdf(item.path) else OdfDocument.open(item.path) for item in (left, right)
        )
        resolved = (tools or Tools()).resolve(
            libreoffice=any(doc is not None for doc in documents), native_tools=operations
        )
        office = resolved.libreoffice
        settings = []
        for document in documents:
            if document is None:
                settings.append(None)
            elif office is None:
                message = "Comparison preparation did not resolve LibreOffice"
                raise ValueError(message)
            else:
                settings.append(
                    native_export_settings(
                        document, office, resolved.timeout, work / "profile", captured_identity=True
                    )
                )
        paths = []
        for item, prepared, kind, name in zip(
            (left, right),
            settings,
            (Step.EXPORT_SOURCE, Step.EXPORT_CANDIDATE),
            ("source", "candidate"),
            strict=True,
        ):
            if prepared is None:
                paths.append(item.path)
                continue
            rendered = work / (name + ".pdf")
            with step(on_progress, kind):
                artifact = acquire_export(
                    operations.export, item.path, rendered, prepared, checkpoint=checkpoint
                )
            paths.append(artifact.path)
        with step(on_progress, Step.COMPARE_FIDELITY):
            report = compare_pdfs(
                paths[0],
                paths[1],
                policy,
                diff_dir=diff_dir,
                render=operations.render,
                checkpoint=checkpoint,
            ).report
        report.subject = f"{candidate.name} vs {source.name}"
        report.sources = (candidate, source)
        return report


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    """A fidelity report under an explicit acceptance policy."""

    schema_version: Literal[4] = field(default=4, init=False)

    report: Report | None
    strict: bool = False
    representation: ArtifactRepresentation | None = None
    difference_output: OutputReceipt | None = None
    secondary_failure: Failure | None = None
    _error: OdfA11yError | None = None
    _difference_without_receipt: Literal[
        CommitObservation.NOT_REQUESTED, CommitObservation.NO_IMAGES, CommitObservation.UNPUBLISHED
    ] = CommitObservation.NOT_REQUESTED

    @JsonProperty
    def difference_state(self) -> CommitObservation:
        """Distinguish no images from an unrequested or failed output."""
        if self.difference_output is not None:
            return self.difference_output.commit_observation
        return self._difference_without_receipt

    @property
    def publications(self) -> dict[str, CommitObservation]:
        """Describe the independent named destinations without exposing their paths."""
        sarif = (
            self.representation.commit_observation
            if self.representation is not None
            else CommitObservation.NOT_REQUESTED
        )
        return {"differences": self.difference_state, "sarif": sarif}

    @JsonProperty
    def failure(self) -> Failure | None:
        """Return the cause of an incomplete comparison."""
        observed = self.diagnostic
        return local_failure(observed) if observed is not None else None

    @property
    def diagnostic(self) -> Failure | None:
        """Return bounded native diagnostic data for explicit local display."""
        return self._error.as_record() if self._error is not None else None

    @JsonProperty
    def inspection_outcome(self) -> OutcomeKind:
        """Report execution or findings independently of publication."""
        if self._error is not None:
            return self._error.outcome_kind
        return (
            outcome_kind([self.report], strict=self.strict) if self.report else OutcomeKind.PASSED
        )

    @property
    def inspection_description(self) -> str:
        """Describe comparison acceptance or failure."""
        return {
            OutcomeKind.PASSED: "Fidelity comparison accepted.",
            OutcomeKind.STRICT_WARNINGS: "Strict fidelity comparison found warnings.",
            OutcomeKind.ERRORS: "Fidelity comparison found errors.",
            OutcomeKind.EXECUTION_FAILURE: "Fidelity comparison could not complete.",
            OutcomeKind.USAGE_ERROR: "Fidelity comparison was refused.",
        }[self.inspection_outcome]

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Combine inspection and requested difference or SARIF output phases."""
        phases = (self.representation, self.difference_output, self.secondary_failure)
        return combine_statuses((
            self.inspection_outcome,
            *(phase.outcome_kind for phase in phases if phase is not None),
        ))

    @JsonProperty
    def next_action(self) -> Remedy | None:
        """Return only actions allowed by the actual operation."""
        failures = (
            self.representation.output.failure
            if self.representation is not None and self.representation.output is not None
            else None,
            self.difference_output.failure if self.difference_output is not None else None,
            self.secondary_failure,
            self.failure,
        )
        if any(failures) and CommitObservation.COMMITTED in self.publications.values():
            return Remedy(RemedyAction.VERIFY_OUTPUT)
        remedy = next(
            (failure.remedy for failure in failures if failure is not None and failure.remedy), None
        )
        if remedy is None and self.difference_output and self.difference_output.failure:
            return Remedy(
                RemedyAction.CHOOSE_EMPTY_DIRECTORY,
                detail="Select a location where difference images can be written.",
            )
        return remedy

    def as_dict(self) -> JsonObject:
        """Serialize the use case's result contract."""
        return record_dict(self)


def _check_difference_directory(destination: Path, inputs: tuple[Path, ...]) -> None:
    if any(path.resolve().is_relative_to(destination.resolve()) for path in inputs):
        message = "A difference directory must not contain a comparison input."
        raise InvalidOption(message)
    require_empty_directory(destination)


def _publish_differences(
    staged: Path,
    destination: Path,
    inputs: tuple[Path, ...],
    checkpoint: Callable[[], None] | None,
) -> None:
    _check_difference_directory(destination, inputs)
    destination.parent.mkdir(parents=True, exist_ok=True)
    sibling = staging_sibling(destination)
    try:

        def copy(source: str, target: str) -> str:
            if checkpoint is not None:
                checkpoint()
            return shutil.copy2(source, target)

        shutil.copytree(staged, sibling, copy_function=copy)
        _check_difference_directory(destination, inputs)
        publish_directory(sibling, destination, checkpoint=checkpoint)
    finally:
        if sibling.exists():
            shutil.rmtree(sibling)


@translate_io
def compare(
    source: str | Path,
    candidate: str | Path,
    *,
    tools: Tools | None = None,
    plan: Plan | str | Path | None = None,
    diff_dir: str | Path | None = None,
    strict: bool = False,
    sarif: SarifRequest | None = None,
    observer: ProgressObserver | None = None,
    native_tools: NativeTools | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> ComparisonResult:
    """Compare captured inputs and publish complete requested outputs independently."""
    if checkpoint is not None:
        checkpoint()
    source, candidate = Path(source), Path(candidate)
    inputs = (
        (candidate, source, Path(plan)) if isinstance(plan, str | Path) else (candidate, source)
    )
    destination = Path(diff_dir) if diff_dir is not None else None
    if destination is not None:
        _check_difference_directory(destination, inputs)
    if sarif is not None and sarif.output is not None:
        sarif.output.check(inputs, excluded_directory=destination)
    approved = None
    result = None
    try:
        if sarif is not None:
            approved = preflight_sarif((candidate, source), sarif.source_root)
        policy = (
            (plan if isinstance(plan, Plan) else load_plan(plan, checkpoint=checkpoint)).fidelity
            if plan is not None
            else Pagination.SAME()
        )
        with tempfile.TemporaryDirectory(prefix="odfa11y-differences-") as work:
            differences = Path(work) / "differences" if destination is not None else None
            report = compare_documents(
                source,
                candidate,
                policy,
                differences,
                tools,
                on_progress=observer,
                native_tools=native_tools,
                approved=approved,
                checkpoint=checkpoint,
            )
            receipt = (
                observe_publication(
                    destination,
                    "inode/directory",
                    lambda: _publish_differences(differences, destination, inputs, checkpoint),
                )
                if destination is not None and differences is not None and differences.is_dir()
                else None
            )
            result = ComparisonResult(
                report,
                strict,
                difference_output=receipt,
                _difference_without_receipt=(
                    CommitObservation.NO_IMAGES
                    if destination is not None and receipt is None
                    else CommitObservation.NOT_REQUESTED
                ),
            )
    except (OdfA11yError, OSError, KeyboardInterrupt) as exc:
        if result is None:
            if isinstance(exc, KeyboardInterrupt):
                raise
            error = IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
            result = ComparisonResult(
                None,
                strict,
                _error=error,
                _difference_without_receipt=(
                    CommitObservation.UNPUBLISHED
                    if destination is not None
                    else CommitObservation.NOT_REQUESTED
                ),
            )
        else:
            result = replace(result, secondary_failure=_comparison_cleanup_failure(result, exc))
    if sarif is None:
        return result
    try:
        representation = represent_sarif(
            sarif,
            (result.report,) if result.report is not None else (),
            approved,
            inputs,
            result.inspection_outcome,
            inspection_failure=result._error,
            excluded_directory=destination,
            checkpoint=checkpoint,
        )
    except Cancelled as error:
        # Difference images may already be visible. Do not lose their receipt
        # when the independently requested SARIF delivery stops before staging.
        representation = ArtifactRepresentation(SARIF_MEDIA_TYPE, error.as_record())
    return replace(result, representation=representation)


def _comparison_cleanup_failure(result: ComparisonResult, error: BaseException) -> Failure:
    published = result.difference_output is not None and result.difference_output.published
    remedy = Remedy(RemedyAction.VERIFY_OUTPUT) if published else None
    if isinstance(error, KeyboardInterrupt):
        return Failure(
            "comparison-cleanup-interrupted",
            "The command was interrupted while cleaning up the comparison.",
            OutcomeKind.EXECUTION_FAILURE,
            remedy,
        )
    return Failure(
        "comparison-cleanup-failed",
        "Private comparison staging could not be cleaned up.",
        OutcomeKind.EXECUTION_FAILURE,
        remedy,
    )
