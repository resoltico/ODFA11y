# SPDX-License-Identifier: AGPL-3.0-only
"""The single catalogue of published result and plan-file contracts."""

from dataclasses import dataclass
from typing import Literal, get_args

from odfa11y.application.audit import AuditResult
from odfa11y.application.batch import BatchPreview, BulkPlan
from odfa11y.application.compare import ComparisonResult
from odfa11y.application.detached import ReviewDraft
from odfa11y.application.doctor import DoctorResult
from odfa11y.application.export import ExportResult
from odfa11y.application.io_errors import OutputReceipt
from odfa11y.application.plan import FormattedPlan, PlanCheck, PlanDiff, PlanResult
from odfa11y.application.settings import WorkflowSettings
from odfa11y.application.verify_evidence import VerificationResult
from odfa11y.batch.record import BATCH_RESULT_VERSION, BatchRecord
from odfa11y.contracts import JsonObject, mapping_contract, schema_for
from odfa11y.contracts.types import computed_hints, record_hints, runtime_union, split
from odfa11y.decisions import Decision, OpenDecision
from odfa11y.plans import PlanHeader, decision_contract, file_contract
from odfa11y.remediate import RemediationResult
from odfa11y.remediate.catalogue import registered_kinds
from odfa11y.report import Finding, Report
from odfa11y.report.command import InvocationFailure
from odfa11y.rules.coverage import RuleExplanation
from odfa11y.rules.registry import RULES
from odfa11y.run.ledger import DecisionObservation, FindingObservation, RunLedger
from odfa11y.run.measurements import Measurement
from odfa11y.run.record import RunInterrupted, RunOutputFailure, RunRecord
from odfa11y.run.verification import ReviewDecision
from odfa11y.targets import Location


@dataclass(frozen=True, slots=True)
class RecordContract:
    """A record annotation, its schema filename and its authoritative version field."""

    name: str
    record: object
    version_owner: object | None = None

    @property
    def schema_version(self) -> int:
        owner = self.version_owner or self.record
        fields = record_hints(owner) | computed_hints(owner)
        annotation, _metadata = split(fields["schema_version"])
        return get_args(annotation)[0]

    @property
    def filename(self) -> str:
        return self.name + ".schema.json"


def _batch_result_contract() -> object:
    hints = record_hints(BatchRecord)
    summary = {name: annotation for name, annotation in hints.items() if not name.startswith("_")}
    return mapping_contract(
        "BatchResult",
        summary
        | computed_hints(BatchRecord)
        | {
            "schema_version": Literal.__getitem__((BATCH_RESULT_VERSION,)),
            "unmeasured_ids": hints["_unmeasured_ids"],
            "cleanup_failure": hints["_cleanup_failure"],
        },
    )


def registered_contracts() -> tuple[RecordContract, ...]:
    """Return schemas for every use case, the shared report and the plan file."""
    return (
        RecordContract("audit", AuditResult),
        RecordContract("invocation-failure", InvocationFailure),
        RecordContract("plan", PlanResult),
        RecordContract("plan-check", PlanCheck),
        RecordContract("plan-format", FormattedPlan),
        RecordContract("plan-diff", PlanDiff),
        RecordContract("remediation", RemediationResult),
        RecordContract("export", ExportResult),
        RecordContract("comparison", ComparisonResult),
        RecordContract("run", RunLedger),
        RecordContract("run-result", RunRecord),
        RecordContract("run-output-failure", RunOutputFailure),
        RecordContract("run-interrupted", RunInterrupted),
        RecordContract("review", ReviewDecision),
        RecordContract("review-draft", ReviewDraft),
        RecordContract("output-receipt", OutputReceipt),
        RecordContract("rule-explanation", RuleExplanation),
        RecordContract("batch", BatchRecord),
        RecordContract("batch-result", _batch_result_contract()),
        RecordContract("bulk-plan", BulkPlan),
        RecordContract("batch-preview", BatchPreview),
        RecordContract("evidence-verification", VerificationResult),
        RecordContract("workflow-settings", WorkflowSettings),
        RecordContract("doctor", DoctorResult),
        RecordContract("report", Report),
        RecordContract("plan-file", file_contract(registered_kinds()), PlanHeader),
    )


def generated_schemas() -> dict[str, JsonObject]:
    """Generate published files from this registry and runtime annotations alone."""
    kinds = registered_kinds()
    findings = runtime_union(
        tuple(
            mapping_contract(
                rule.id + "Finding",
                {
                    "rule_id": Literal.__getitem__((rule.id,)),
                    "message": str,
                    "location": Location | None,
                    "details": rule.details,
                    "severity": Literal.__getitem__((rule.severity.value,)),
                    "category": Literal.__getitem__((rule.category,)),
                },
            )
            for rule in RULES.values()
        ),
    )
    overrides: dict[object, object] = {
        Finding: findings,
        FindingObservation: runtime_union(
            tuple(
                mapping_contract(
                    rule.id + "Observation",
                    {
                        "rule_id": Literal.__getitem__((rule.id,)),
                        "message": str,
                        "location": Location | None,
                        "details": rule.details,
                    },
                )
                for rule in RULES.values()
            )
        ),
        Report: Report[Measurement],
        Decision: decision_contract(kinds, open_decision=False),
        DecisionObservation: decision_contract(kinds, open_decision=False),
        OpenDecision: decision_contract(kinds, open_decision=True),
    }
    return {
        contract.name: {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": "urn:odfa11y:schema:" + contract.name,
            **schema_for(
                contract.record,
                input=contract.name == "plan-file",
                overrides=overrides,
                references={Report: "Report", OpenDecision: "OpenDecision", Finding: "Finding"}
                if contract.name == "run-result"
                else None,
            ),
        }
        for contract in registered_contracts()
    }
