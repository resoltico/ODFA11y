# SPDX-License-Identifier: AGPL-3.0-only
"""Portable facts sealed by the fixed run workflow."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Literal, cast, get_args

from odfa11y.audit.engine import BLOCKING_RULES
from odfa11y.concepts.review import ReviewTopic
from odfa11y.contracts import JsonObject, JsonValue, Pattern, decode, record_dict
from odfa11y.errors import Failure, PackageError, Remedy, RemedyAction
from odfa11y.native.tools import Toolchain
from odfa11y.odf import Detection
from odfa11y.odf.schema import SchemaSummary
from odfa11y.pdf.structure.fonts import Font
from odfa11y.pdf.validation import PdfTarget, RuleObservation
from odfa11y.plans import SOURCE_SHA256_PATTERN, FidelityPolicy, PlanHeader
from odfa11y.progress import Stage
from odfa11y.remediate.catalogue import registered_kinds
from odfa11y.report.model import ReportKind
from odfa11y.rules.registry import RULES, Severity
from odfa11y.run.measurements import SealedMeasurement
from odfa11y.run.record import RUN_CONTRACT, RunContract, Trace
from odfa11y.run.remediation import RemediationObservation
from odfa11y.status import (
    OutcomeKind,
    Profile,
    SkipReason,
    WarningPolicy,
    combine_statuses,
    gate_status,
)
from odfa11y.targets import Location, Target

type Digest = Annotated[str, Pattern(SOURCE_SHA256_PATTERN)]


def _freeze_payload(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze_payload(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_freeze_payload(item) for item in value)
    return value


def _freeze_measurement(value: SealedMeasurement) -> SealedMeasurement:
    updates = {
        item.name: _freeze_payload(member)
        for item in fields(value)
        if item.init and isinstance(member := getattr(value, item.name), Mapping | list | tuple)
    }
    return replace(value, **updates) if updates else value


class ArtifactRole(StrEnum):
    LEDGER = "ledger"
    REVIEW_SHEET = "review-sheet"
    CANDIDATE = "candidate"
    SOURCE_PDF = "source-pdf"
    CANDIDATE_PDF = "candidate-pdf"
    VALIDATOR_REPORT = "validator-report"
    DIFF_IMAGE = "diff-image"

    @property
    def label(self) -> str:
        return {
            self.LEDGER: "Run ledger",
            self.REVIEW_SHEET: "Recorded evidence report",
            self.CANDIDATE: "Guarded candidate document",
            self.SOURCE_PDF: "Source PDF",
            self.CANDIDATE_PDF: "Candidate PDF",
            self.VALIDATOR_REPORT: "Retained veraPDF report",
            self.DIFF_IMAGE: "Rendered difference image",
        }[self]

    @property
    def meaning(self) -> str:
        return {
            self.LEDGER: "The typed run ledger.",
            self.REVIEW_SHEET: "The derived HTML review sheet.",
            self.CANDIDATE: "The guarded candidate OpenDocument file.",
            self.SOURCE_PDF: "The admitted source PDF.",
            self.CANDIDATE_PDF: "The admitted candidate PDF.",
            self.VALIDATOR_REPORT: "The redacted native validator report.",
            self.DIFF_IMAGE: "A rendered page comparison image.",
        }[self]


@dataclass(frozen=True, slots=True)
class ArtifactEntry:
    role: ArtifactRole
    name: str
    index: int | None = None


@dataclass(frozen=True, slots=True)
class FindingObservation:
    rule_id: str
    message: str
    location: Location | None
    details: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        object.__setattr__(self, "details", _freeze_payload(self.details))

    @property
    def severity(self) -> Severity:
        return RULES[self.rule_id].severity


@dataclass(frozen=True, slots=True)
class DecisionObservation:
    """Portable answer using its registered decision contract at decode."""

    kind_id: str
    target: Target | None
    answer: Mapping[str, JsonValue]

    def __post_init__(self) -> None:
        kind = registered_kinds().get(self.kind_id)
        if kind is None or not kind.scope.accepts(self.target):
            message = "A stored answer has an unsupported kind or target scope."
            raise PackageError(message)
        decode(kind.answer_type, self.answer, label="recorded answer", error=PackageError)
        object.__setattr__(self, "answer", _freeze_payload(self.answer))


@dataclass(frozen=True, slots=True)
class ReportObservation:
    kind: ReportKind
    facts: tuple[SealedMeasurement, ...]
    findings: tuple[FindingObservation, ...]
    review_topics: tuple[ReviewTopic, ...]
    _error_count: int = field(init=False, repr=False)
    _warning_count: int = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", tuple(_freeze_measurement(item) for item in self.facts))
        counts = Counter(finding.severity for finding in self.findings)
        object.__setattr__(self, "_error_count", counts[Severity.ERROR])
        object.__setattr__(self, "_warning_count", counts[Severity.WARNING])

    @property
    def error_count(self) -> int:
        return self._error_count

    @property
    def warning_count(self) -> int:
        return self._warning_count


@dataclass(frozen=True, slots=True)
class ObservedStage:
    report: ReportObservation | None
    kind: Literal["observed"] = field(default="observed", init=False)


RecordedStageAction = Literal[
    RemedyAction.REGENERATE_PLAN,
    RemedyAction.REBIND_PLAN,
    RemedyAction.CHOOSE_OUTPUT,
    RemedyAction.VERIFY_OUTPUT,
    RemedyAction.RESUME_BATCH,
    RemedyAction.INSTALL_TOOL,
    RemedyAction.EDIT_IN_APPLICATION,
    RemedyAction.EMBED_RESOURCE,
]


@dataclass(frozen=True, slots=True)
class RecordedStageRemedy(Remedy):
    """The stable recovery vocabulary admitted by the portable run ledger."""

    action: RecordedStageAction


@dataclass(frozen=True, slots=True)
class RecordedStageFailure(Failure):
    """Retain stage diagnostics independently of application recovery controls."""

    remedy: RecordedStageRemedy | None = None

    @classmethod
    def observe(cls, failure: Failure) -> RecordedStageFailure:
        remedy = failure.remedy
        retained = (
            RecordedStageRemedy(
                cast(RecordedStageAction, remedy.action), remedy.target, remedy.detail
            )
            if remedy is not None and remedy.action in get_args(RecordedStageAction)
            else None
        )
        return cls(
            failure.code,
            failure.message,
            failure.outcome_kind,
            retained,
            failure.problems,
            failure.details,
        )


@dataclass(frozen=True, slots=True)
class RemediatedStage:
    observation: RemediationObservation
    materialization_failure: RecordedStageFailure | None = None
    kind: Literal["remediation"] = field(default="remediation", init=False)

    @property
    def supplies_candidate(self) -> bool:
        return self.observation.accepted and self.materialization_failure is None


@dataclass(frozen=True, slots=True)
class ValidatedStage:
    candidate_sha256: Digest
    report_sha256: Digest
    returncode: Literal[0, 1]
    failures: tuple[RuleObservation, ...]
    kind: Literal["validated"] = field(default="validated", init=False)


@dataclass(frozen=True, slots=True)
class FailedStage:
    kind: Literal["refused", "crashed"]
    failure: RecordedStageFailure


@dataclass(frozen=True, slots=True)
class SkippedStage:
    reason: SkipReason
    dependency: Stage | None
    kind: Literal["skipped"] = field(default="skipped", init=False)


@dataclass(frozen=True, slots=True)
class InapplicableStage:
    reason: str
    kind: Literal["not-applicable"] = field(default="not-applicable", init=False)


type Outcome = (
    ObservedStage
    | RemediatedStage
    | ValidatedStage
    | FailedStage
    | SkippedStage
    | InapplicableStage
)


@dataclass(frozen=True, slots=True)
class LedgerStage:
    name: Stage
    outcome: Outcome

    def exit(self, policy: WarningPolicy) -> OutcomeKind:
        match self.outcome:
            case FailedStage(kind="crashed"):
                return OutcomeKind.EXECUTION_FAILURE
            case FailedStage(failure=failure):
                return failure.outcome_kind
            case ValidatedStage(returncode=1):
                return OutcomeKind.ERRORS
            case RemediatedStage(materialization_failure=failure) if failure is not None:
                return failure.outcome_kind
            case RemediatedStage(observation=observation) if not observation.accepted:
                return OutcomeKind.ERRORS
            case ObservedStage(report=report) if report is not None:
                if self.name is not Stage.AUDIT_SOURCE or source_blocked(report):
                    return gate_status(report, policy.strict)
        return OutcomeKind.PASSED


def source_blocked(report: ReportObservation) -> bool:
    return any(RULES[finding.rule_id] in BLOCKING_RULES for finding in report.findings)


@dataclass(frozen=True, slots=True)
class RunLedger:
    document: Detection
    source_name: str
    source_sha256: Digest
    source_schema: SchemaSummary | None
    fidelity_policy: FidelityPolicy
    plan: PlanHeader
    decisions: tuple[DecisionObservation, ...]
    profile: Profile
    warning_policy: WarningPolicy
    pdf_target: PdfTarget
    toolchain: Toolchain
    stages: tuple[LedgerStage, ...]
    artifacts: tuple[ArtifactEntry, ...]
    source_fonts: tuple[Font, ...] | None
    candidate_fonts: tuple[Font, ...] | None
    semantic_trace: tuple[Trace, ...]
    batch_binding: str | None
    tool_timeout: float
    wall_time: float | None
    evidence_bytes: int | None
    odfa11y: str
    python: str
    platform: str
    environment: Mapping[str, str | None]
    libraries: Mapping[str, str]
    schemas: Mapping[str, str]
    schema_version: Literal[2] = field(default=2, init=False)
    contract: RunContract = field(default=RUN_CONTRACT, init=False)

    def __post_init__(self) -> None:
        for name in ("environment", "libraries", "schemas"):
            object.__setattr__(self, name, MappingProxyType(dict(getattr(self, name))))

    def as_dict(self) -> JsonObject:
        return record_dict(self)

    def stage(self, stage: Stage) -> LedgerStage:
        return next(item for item in self.stages if item.name is stage)

    def report(self, stage: Stage) -> ReportObservation | None:
        outcome = self.stage(stage).outcome
        return outcome.report if isinstance(outcome, ObservedStage) else None

    def artifact(self, role: ArtifactRole) -> str | None:
        return next((artifact.name for artifact in self.artifacts if artifact.role is role), None)

    @property
    def outcome_kind(self) -> OutcomeKind:
        return combine_statuses(stage.exit(self.warning_policy) for stage in self.stages)

    @property
    def failed_stage(self) -> Stage | None:
        return next((stage.name for stage in self.stages if stage.exit(self.warning_policy)), None)
