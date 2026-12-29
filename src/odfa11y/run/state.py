# SPDX-License-Identifier: AGPL-3.0-only
"""Prepared inputs and artifacts produced by the run's declared stages."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from odfa11y.audit.engine import DocumentAudit
from odfa11y.audit.export import AdmittedPdf, Exporter
from odfa11y.budget import Budget
from odfa11y.capture import CapturedSource
from odfa11y.decisions import Decision
from odfa11y.families.spec import FamilySpec
from odfa11y.native.tools import ResolvedTools
from odfa11y.native.verapdf import Validator
from odfa11y.odf import OdfDocument
from odfa11y.pdf.fidelity.compare import FidelityResult, Rasterizer
from odfa11y.pdf.validation import PdfTarget, VeraPdfResult
from odfa11y.plans import Plan
from odfa11y.progress import ProgressObserver
from odfa11y.remediate import Candidate
from odfa11y.report import Report
from odfa11y.status import Profile, WarningPolicy
lazy from odfa11y.pdf.structure.fonts import Font
lazy from odfa11y.run.record import RunProvenance, Trace
lazy from odfa11y.run.semantic_trace import SourceSemantics


class RunOperations(Protocol):
    @property
    def render(self) -> Rasterizer: ...

    @property
    def validate(self) -> Validator: ...

    @property
    def export(self) -> Exporter: ...


@dataclass(frozen=True, slots=True)
class CandidateValidation:
    report: VeraPdfResult
    pdf_sha256: str


@dataclass(frozen=True, slots=True)
class RunState:
    source: CapturedSource
    document: OdfDocument
    plan: Plan
    decisions: tuple[Decision, ...]
    family: FamilySpec
    tools: ResolvedTools
    operations: RunOperations
    profile: Profile
    observer: ProgressObserver | None
    work: Path
    provenance: RunProvenance
    warning_policy: WarningPolicy = WarningPolicy.REVIEW
    pdf_target: PdfTarget = PdfTarget.UA1
    private_validator_report: Path | None = None
    batch_binding: str | None = None
    budget: Budget = field(default_factory=Budget)
    source_audit: DocumentAudit | None = None
    source_semantics: SourceSemantics | None = None
    audited_source: OdfDocument | None = None
    candidate: Candidate | None = None
    candidate_path: Path | None = None
    candidate_report: Report | None = None
    source_pdf: AdmittedPdf | None = None
    candidate_pdf: AdmittedPdf | None = None
    pdf_report: Report | None = None
    semantic_trace: tuple[Trace, ...] = ()
    source_fonts: tuple[Font, ...] | None = None
    candidate_fonts: tuple[Font, ...] | None = None
    validation: CandidateValidation | None = None
    fidelity: FidelityResult | None = None
