# SPDX-License-Identifier: AGPL-3.0-only
"""The data a pipeline run produces: stage results, options and the run record."""

import hashlib
import json
import platform
import sys
from dataclasses import dataclass, field
from enum import StrEnum
from importlib import metadata
from typing import Annotated, Literal, get_args

from odfa11y.contracts import JsonProperty, Pattern, record_dict
from odfa11y.errors import Failure, IoFailure, Remedy, RemedyAction
from odfa11y.native.libreoffice import pdf_export_options
from odfa11y.native.tools import NativeLocale, Toolchain
from odfa11y.odf import Detection, provenance
from odfa11y.pdf.validation import PdfTarget
from odfa11y.plans import SOURCE_SHA256_PATTERN, Plan
from odfa11y.status import (
    CommitObservation,
    Crashed,
    GateFailed,
    NotApplicable,
    OutcomeKind,
    Passed,
    Profile,
    Refused,
    Skipped,
    StageCompletion,
    StageGate,
    StageOutcome,
    WarningPolicy,
)
from odfa11y.version import __version__
lazy from odfa11y.contracts import JsonObject
lazy from odfa11y.decisions import Decision
lazy from odfa11y.pdf.structure.fonts import Font
lazy from odfa11y.plans import FidelityPolicy, PlanHeader
lazy from odfa11y.progress import ProgressDeliveryFailure, Stage
lazy from odfa11y.remediate import RemediationResult
lazy from odfa11y.report import Report
lazy from odfa11y.targets import Fingerprint

RECORD_SCHEMA_VERSION = 2
RESULT_SCHEMA_VERSION = 3
MAX_RUN_BYTES = 32 * 1024 * 1024
CANDIDATE_PDF_NAME = "remediated.pdf"
VALIDATOR_REPORT_NAME = "verapdf.xml"
RunContract = Literal["assurance-2026-12-schema-diagnostics"]
RUN_CONTRACT = get_args(RunContract)[0]
LIBRARIES = ("lxml", "pillow", "pypdf", "pypdfium2")


@dataclass(frozen=True, slots=True)
class RunProvenance:
    """Values measured once while preparing the invocation."""

    locale: NativeLocale
    odfa11y: str
    python: str
    platform: str
    libraries: tuple[tuple[str, str], ...]
    schemas: tuple[tuple[str, str], ...]

    @classmethod
    def capture(cls) -> RunProvenance:
        return cls(
            NativeLocale.capture(),
            __version__,
            sys.version.split()[0],
            platform.platform(),
            tuple(_library_versions().items()),
            tuple((name, entry["sha256"]) for name, entry in provenance().items()),
        )


@dataclass(frozen=True, slots=True)
class StageResult:
    """One declared stage and its single typed outcome."""

    name: Stage
    outcome: StageOutcome[Report]
    remediation: RemediationResult | None = None

    @property
    def report(self) -> Report | None:
        return self.outcome.report if isinstance(self.outcome, Passed | GateFailed) else None

    @JsonProperty
    def completion(self) -> StageCompletion:
        if self.remediation is not None and self.remediation.violations:
            return StageCompletion.COMPLETED
        match self.outcome:
            case Refused():
                return StageCompletion.REFUSED
            case Crashed():
                return StageCompletion.CRASHED
            case Skipped():
                return StageCompletion.SKIPPED
            case NotApplicable():
                return StageCompletion.NOT_APPLICABLE
            case _:
                return StageCompletion.COMPLETED

    @JsonProperty
    def gate(self) -> StageGate:
        return StageGate.for_stage(
            self.name, self.completion, blocked=not isinstance(self.outcome, Passed)
        )

    def as_dict(self) -> JsonObject:
        return record_dict(self)


class QuestionArtifact(StrEnum):
    SOURCE = "source"
    CANDIDATE = "candidate"
    PDF = "pdf"

    @property
    def meaning(self) -> str:
        return {
            self.SOURCE: "Review the original OpenDocument.",
            self.CANDIDATE: "Review the guarded candidate OpenDocument.",
            self.PDF: "Review the exact candidate PDF.",
        }[self]

    @property
    def label(self) -> str:
        return {
            self.SOURCE: "Source document",
            self.CANDIDATE: "Guarded candidate document",
            self.PDF: "Candidate PDF",
        }[self]

    @property
    def producer(self) -> Stage:
        return {
            self.SOURCE: Stage.AUDIT_SOURCE,
            self.CANDIDATE: Stage.AUDIT_REMEDIATED,
            self.PDF: Stage.AUDIT_PDF,
        }[self]


@dataclass(frozen=True, slots=True)
class FindingReference:
    """The stable identity of a particular occurrence in a stage report."""

    stage: Stage
    position: int
    rule_id: str

    @property
    def id(self) -> str:
        return f"{self.stage}.{self.position}.{self.rule_id}"

    @property
    def anchor(self) -> str:
        return f"finding-{self.id}"


@dataclass(frozen=True, slots=True)
class TraceReference:
    """Position of a trace in the ledger's ordered semantic observations."""

    position: int

    @property
    def anchor(self) -> str:
        return f"trace-{self.position}"


@dataclass(frozen=True, slots=True)
class ReviewQuestion:
    """One review instruction bound to a specific artifact role."""

    key: str
    text: str
    artifact: QuestionArtifact = QuestionArtifact.SOURCE
    reference: FindingReference | TraceReference | None = None

    @JsonProperty
    def id(self) -> str:
        return f"{self.artifact}.{self.key}"

    @JsonProperty
    def producer(self) -> Stage:
        return self.artifact.producer


@dataclass(frozen=True, slots=True)
class TraceDecision:
    """Identity of a reviewed answer present in the sealed run's decision list."""

    kind_id: str
    target: str
    fingerprint: Fingerprint


@dataclass(frozen=True, slots=True)
class Trace:
    kind: Literal["figure", "link", "table"]
    location: str
    state: Literal["matched", "mismatch", "missing", "ambiguous", "unmeasured"]
    detail: str
    page: int | None = None
    source_location: str | None = None
    source_values: tuple[str, ...] = ()
    candidate_values: tuple[str, ...] = ()
    observed_values: tuple[str, ...] = ()
    pdf_objects: tuple[int, ...] = ()
    reviewed: tuple[TraceDecision, ...] = ()

    @property
    def mismatch_message(self) -> str:
        return f"{self.location}: {self.detail}"

    @property
    def assessment(
        self,
    ) -> Literal[
        "reviewed-change-survived", "observed-preserved", "review-needed", "blocking-mismatch"
    ]:
        if self.state == "mismatch":
            return "blocking-mismatch"
        if self.state != "matched":
            return "review-needed"
        if self.reviewed and self.source_values != self.candidate_values:
            return "reviewed-change-survived"
        return "observed-preserved"

    @property
    def label(self) -> str:
        return {
            "reviewed-change-survived": "Reviewed change survived",
            "observed-preserved": "Preserved in the observed PDF",
            "review-needed": "Review needed",
            "blocking-mismatch": "Blocking mismatch",
        }[self.assessment]


@dataclass(frozen=True, slots=True)
class ValidationEvidence:
    """Exact PDF validated and exact retained report bytes."""

    candidate_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    report_sha256: Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]
    returncode: Literal[0, 1]


@dataclass(frozen=True, slots=True)
class RunRecord:
    """The ordered stage results of a run and the facts that identify it."""

    document: Detection
    source_name: str
    source_sha256: str
    fidelity_policy: FidelityPolicy
    profile: Profile
    stages: tuple[StageResult, ...] = ()
    toolchain: Toolchain = field(default_factory=Toolchain)
    fonts: dict[str, tuple[Font, ...] | None] = field(default_factory=dict)
    human_review: tuple[ReviewQuestion, ...] = ()
    plan: PlanHeader | None = None
    decisions: tuple[Decision, ...] = ()
    warning_policy: WarningPolicy = WarningPolicy.REVIEW
    pdf_target: PdfTarget = PdfTarget.UA1
    tool_timeout: float = 120.0
    batch_binding: str | None = None
    semantic_trace: tuple[Trace, ...] = ()
    wall_time: float | None = None
    evidence_bytes: int | None = None
    validation_evidence: ValidationEvidence | None = None
    contract: RunContract = field(default=RUN_CONTRACT, init=False)
    _provenance: RunProvenance = field(default_factory=RunProvenance.capture, repr=False)
    _progress_failures: tuple[ProgressDeliveryFailure, ...] = ()
    _sealed_outcome: OutcomeKind = field(kw_only=True)
    _sealed_failed_stage: Stage | None = field(kw_only=True)

    @property
    def progress_failures(self) -> tuple[ProgressDeliveryFailure, ...]:
        return self._progress_failures

    @property
    def strict(self) -> bool:
        """Whether warnings fail the gates."""
        return self.warning_policy.strict

    @JsonProperty
    def failed_stage(self) -> Stage | None:
        """The first failed stage, if any."""
        return self._sealed_failed_stage

    @property
    def passed(self) -> bool:
        """Whether no stage failed."""
        return self.failed_stage is None

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Combine execution, usage and finding outcomes by explicit precedence."""
        return self._sealed_outcome

    @JsonProperty
    def plan_sha256(self) -> str:
        """Digest of the operations, fidelity policy and profile, independent of file layout."""
        plan = {
            "plan": Plan(self.plan, self.decisions, self.fidelity_policy).as_dict()
            if self.plan
            else None,
            "fidelity_policy": self.fidelity_policy.as_dict(),
            "profile": self.profile.value,
            "pdf_target": self.pdf_target.value,
            "warning_policy": self.warning_policy.value,
        }
        return hashlib.sha256(json.dumps(plan, sort_keys=True).encode("utf-8")).hexdigest()

    def as_dict(self) -> JsonObject:
        """Serialize the typed execution record.

        Returns
        -------
        JsonObject
            Published fields and computed assurance measurements.

        """
        return record_dict(self)

    @JsonProperty
    def schema_version(self) -> Literal[3]:
        """The invocation result format, independent of the sealed record."""
        return RESULT_SCHEMA_VERSION

    @JsonProperty
    def odfa11y(self) -> str:
        """The generator version."""
        return self._provenance.odfa11y

    @JsonProperty
    def python(self) -> str:
        """The interpreter version."""
        return self._provenance.python

    @JsonProperty
    def platform(self) -> str:
        """The execution platform identity."""
        return self._provenance.platform

    @JsonProperty
    def environment(self) -> dict[str, str | None]:
        """The locale variables affecting native execution."""
        return dict(self._provenance.locale.variables)

    @JsonProperty
    def libraries(self) -> dict[str, str]:
        """Installed runtime dependency versions."""
        return dict(self._provenance.libraries)

    @JsonProperty
    def schemas(self) -> dict[str, str]:
        """Digests of bundled normative schema inputs."""
        return dict(self._provenance.schemas)

    @JsonProperty
    def export_options(self) -> dict[str, dict[str, str]]:
        """The authoritative LibreOffice export options."""
        return pdf_export_options(pdf2=self.pdf_target is PdfTarget.UA2)

    @JsonProperty
    def recorded_gate(self) -> StageGate:
        """The run's aggregate gate is separate from application or transport failures."""
        return StageGate.ACCEPTED if self.passed else StageGate.BLOCKED


type RunOutputPhase = Literal[
    "private-unavailable",
    "private-write",
    "private-after-commit",
    "evidence-sync",
    "evidence-cleanup",
]


@dataclass(frozen=True, slots=True)
class RunOutputFailure:
    """A sealed primary run with a secondary output or durability failure."""

    evidence_directory: str
    evidence_outcome: OutcomeKind
    failure: Failure
    output_phase: RunOutputPhase
    evidence_status: Literal["sealed"] = field(default="sealed", init=False)
    outcome_kind: Literal[OutcomeKind.EXECUTION_FAILURE] = field(
        default=OutcomeKind.EXECUTION_FAILURE, init=False
    )
    kind: Literal["run-output-failure"] = field(default="run-output-failure", init=False)
    schema_version: Literal[3] = field(default=3, init=False)

    @property
    def requested_private_commit(self) -> CommitObservation:
        """Return the private output observation when that output was requested."""
        return {
            "private-after-commit": CommitObservation.COMMITTED,
            "private-write": CommitObservation.UNPUBLISHED,
            "private-unavailable": CommitObservation.UNPUBLISHED,
            "evidence-sync": CommitObservation.UNPUBLISHED,
            "evidence-cleanup": CommitObservation.COMMITTED,
        }[self.output_phase]

    def as_dict(self) -> JsonObject:
        return record_dict(self)


class SealedRunOutputError(IoFailure):
    """Report a secondary failure alongside committed primary evidence."""

    def __init__(
        self,
        record: RunRecord,
        directory: str,
        message: str,
        phase: RunOutputPhase,
        *,
        remedy: Remedy | None = None,
    ) -> None:
        super().__init__(message, remedy=remedy)
        self.record = record
        self.outcome = RunOutputFailure(directory, record.outcome_kind, self.as_record(), phase)


class PrivateValidatorReportError(SealedRunOutputError):
    """The primary run committed before the requested private report failed."""

    code = "private-validator-output-failed"

    def __init__(
        self,
        record: RunRecord,
        directory: str,
        message: str,
        *,
        unavailable: bool = False,
        committed: bool = False,
    ) -> None:
        phase: RunOutputPhase = (
            "private-unavailable"
            if unavailable
            else ("private-after-commit" if committed else "private-write")
        )
        remedy = Remedy(RemedyAction.VERIFY_OUTPUT) if committed else None
        super().__init__(record, directory, message, phase, remedy=remedy)


class SealedRunSyncFailure(SealedRunOutputError):
    """The run primary evidence was committed with unconfirmed durability."""

    code = "evidence-sync-failed"
    default_remedy = Remedy(RemedyAction.VERIFY_OUTPUT)

    def __init__(self, record: RunRecord, directory: str, message: str) -> None:
        super().__init__(record, directory, message, "evidence-sync")


class SealedRunCleanupFailure(SealedRunOutputError):
    """Private staging could not be cleaned up after publication."""

    code = "evidence-cleanup-failed"
    default_remedy = Remedy(RemedyAction.VERIFY_OUTPUT)

    def __init__(self, record: RunRecord, directory: str) -> None:
        message = "Primary evidence was sealed, but private staging could not be cleaned up."
        super().__init__(record, directory, message, "evidence-cleanup")


class SealedRunInterruption(KeyboardInterrupt):
    """The operation was interrupted after committing the primary evidence."""

    def __init__(
        self,
        record: RunRecord,
        directory: str,
        *,
        requested_private_commit: CommitObservation = CommitObservation.UNKNOWN,
    ) -> None:
        super().__init__("The command was interrupted after sealing evidence.")
        self.record = record
        self.requested_private_commit = requested_private_commit
        self.outcome = RunInterrupted(directory, record.outcome_kind)


@dataclass(frozen=True, slots=True)
class RunInterrupted:
    evidence_directory: str
    evidence_outcome: OutcomeKind
    evidence_status: Literal["sealed"] = field(default="sealed", init=False)
    outcome_kind: Literal[OutcomeKind.EXECUTION_FAILURE] = field(
        default=OutcomeKind.EXECUTION_FAILURE, init=False
    )
    kind: Literal["run-interrupted"] = field(default="run-interrupted", init=False)
    schema_version: Literal[1] = field(default=1, init=False)

    def as_dict(self) -> JsonObject:
        return record_dict(self)


def _library_versions() -> dict[str, str]:
    versions = {}
    for name in LIBRARIES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "unknown"
    return versions
