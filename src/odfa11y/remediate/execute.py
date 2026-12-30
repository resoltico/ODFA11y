# SPDX-License-Identifier: AGPL-3.0-only
"""Execute reviewed decisions and return every outcome and publication guard violation."""

from dataclasses import dataclass, field, replace
from pathlib import Path
lazy from collections.abc import Callable, Sequence

from odfa11y.audit.engine import DocumentAudit, audit_document
from odfa11y.audit.schema import audit_schema
from odfa11y.concepts import opaque_payloads
from odfa11y.concepts.preservation import ProtectedPackage
from odfa11y.decisions import Decision
from odfa11y.decisions.constraints import check_plan
from odfa11y.decisions.edit import Outcome, Status
from odfa11y.errors import DocumentRefusal, PackageError, PlanError
from odfa11y.families import require_spec
from odfa11y.odf import OdfDocument, Use, regressions
from odfa11y.odf.allowance import Allowance
from odfa11y.odf.schema import MeasuredSchema, SchemaMeasurement, measure_schema
from odfa11y.plans import Plan
from odfa11y.remediate.candidate import Candidate, RefusedCandidate
from odfa11y.remediate.document_ops import COMMON_KINDS
from odfa11y.remediate.result import (
    DecisionPrediction,
    PublicationState,
    RemediationResult,
    UnansweredReview,
    Violation,
)
from odfa11y.remediate.schema_assurance import (
    CompletedSchemaCheck,
    SchemaChange,
    SchemaTransition,
    SkippedSchemaCheck,
)
from odfa11y.remediate.violations import ViolationKind
from odfa11y.report import Finding, Report
lazy from odfa11y.odf import SchemaResult


def require_remediable(document: OdfDocument, source: Path) -> None:
    document.require(Use.REMEDIATE)
    require_spec(document.kind)
    _require_consistent_kind(document, source)


@dataclass(slots=True)
class _Execution:
    outcomes: list[Outcome] = field(default_factory=list)
    violations: list[Violation] = field(default_factory=list)
    usable: bool = True
    allowance: Allowance = field(default_factory=Allowance)


def execute_decisions(
    document: OdfDocument,
    source: Path,
    decisions: Sequence[Decision],
    *,
    plan: Plan | None = None,
    source_audit: DocumentAudit | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> Candidate | RefusedCandidate:
    if checkpoint is not None:
        checkpoint()
    require_spec(document.kind)
    before = ProtectedPackage.capture(document)
    opaque_before = opaque_payloads(document)
    measurement = source_audit.schema if source_audit is not None else measure_schema(document)
    if measurement is None:
        message = "Remediation requires the source schema measurement."
        raise PackageError(message)
    schema_before = measurement.for_document(document)
    audit_before = (
        source_audit.report
        if source_audit is not None
        else audit_document(document, subject=source.name)
    )
    unanswered = _unanswered(document, plan) if plan else ()
    state = _run_decisions(document, decisions, checkpoint)
    if checkpoint is not None:
        checkpoint()
    schema_after = _postconditions(document, before, opaque_before, state=state)
    change, violation = _schema_check(schema_before, schema_after)
    if violation:
        state.violations.append(violation)
    schema = SchemaTransition(measurement.summary, change)
    if checkpoint is not None:
        checkpoint()
    candidate = audit_document(document, subject=source.name)
    if schema_after is not None:
        audit_schema(document, candidate, schema_after)
    predictions = (
        tuple(_predict(decision, audit_before, candidate) for decision in plan.decisions)
        if plan is not None
        else ()
    )
    result = RemediationResult(
        _source=source,
        _destination=None,
        outcomes=tuple(state.outcomes),
        _schema=schema,
        publication=PublicationState.REFUSED if state.violations else PublicationState.PREVIEW,
        violations=tuple(state.violations),
        decisions=tuple(decisions),
        predictions=predictions,
        candidate=candidate,
        unanswered=unanswered,
    )
    if state.violations:
        return RefusedCandidate(result)
    return Candidate(document, document.checkpoint(), result)


def _unanswered(document: OdfDocument, plan: Plan) -> tuple[UnansweredReview, ...]:
    reviews = []
    applicable = (*COMMON_KINDS, *require_spec(document.kind).kinds)
    for question in plan.unanswered:
        kind = question.kind
        reason = None
        if kind not in applicable:
            reason = "The decision kind is unavailable for this source family."
        elif question.path is not None and kind.domain is not None:
            try:
                current = kind.domain.binding(document, question.path)
                if question.fingerprint is not None and current.fingerprint != question.fingerprint:
                    reason = (
                        "The target fingerprint changed since this unanswered block was generated."
                    )
            except (PlanError, DocumentRefusal) as error:
                reason = error.message
        reviews.append(
            UnansweredReview(
                question.kind_id, question.path, reason is not None, reason, question.declined
            )
        )
    return tuple(reviews)


def _predict(decision: Decision, before: Report, after: Report) -> DecisionPrediction:
    def related(finding: Finding) -> bool:
        if finding.rule not in decision.kind.resolves:
            return False
        return decision.target is None or (
            finding.location is not None and finding.location.path == decision.target.path
        )

    previous = tuple(finding for finding in before.findings if related(finding))
    remaining = tuple(finding for finding in after.findings if related(finding))
    keys = {(finding.rule.id, finding.location) for finding in remaining}
    resolved = tuple(
        finding for finding in previous if (finding.rule.id, finding.location) not in keys
    )
    return DecisionPrediction(
        decision.kind.id, decision.target.path if decision.target else None, resolved, remaining
    )


def _run_decisions(
    document: OdfDocument, decisions: Sequence[Decision], checkpoint: Callable[[], None] | None
) -> _Execution:
    state = _Execution()
    try:
        check_plan(document, decisions)
    except DocumentRefusal as exc:
        state.violations.append(Violation(ViolationKind.FOREIGN_OPERATION, str(exc)))
        state.outcomes.extend(
            Outcome(
                decision.kind.id,
                Status.FAILED,
                exc.message,
                failure=exc.as_record(),
                _decision_target=decision.target.path if decision.target else None,
                _attempted=False,
            )
            for decision in decisions
        )
        return state
    for index, decision in enumerate(decisions):
        if checkpoint is not None:
            checkpoint()
        _run_decision(document, decision, state)
        if not state.usable:
            state.outcomes.extend(
                Outcome(
                    remaining.kind.id,
                    Status.FAILED,
                    "Not run after document-model integrity failure",
                    _decision_target=remaining.target.path if remaining.target else None,
                    _attempted=False,
                )
                for remaining in decisions[index + 1 :]
            )
            break
    return state


def _run_decision(document: OdfDocument, decision: Decision, state: _Execution) -> None:
    before = document.checkpoint()
    xml_before = ProtectedPackage.capture(document)
    allowance = Allowance()
    try:
        result = decision.kind.edit(document, decision)
        produced = result.outcomes
        allowance = result.allowance
    except DocumentRefusal as exc:
        produced = (Outcome(decision.kind.id, Status.FAILED, exc.message, failure=exc.as_record()),)
    target = decision.target.path if decision.target else None
    state.outcomes.extend(replace(outcome, _decision_target=target) for outcome in produced)
    state.violations.extend(
        Violation(ViolationKind.FAILED_OUTCOME, outcome.message, outcome.kind_id, outcome.target)
        for outcome in produced
        if outcome.status == Status.FAILED
    )
    try:
        changed = document.changed_since(before)
    except PackageError as exc:
        state.violations.append(
            Violation(ViolationKind.PROTECTED_CONTENT, str(exc), decision.kind.id)
        )
        state.usable = False
        return
    if problem := _check_edit_accounting(decision, produced, changed):
        state.violations.append(Violation(ViolationKind.EDIT_ACCOUNTING, problem, decision.kind.id))
    state.allowance |= allowance
    if not xml_before.preserved(ProtectedPackage.capture(document), allowance):
        state.violations.append(
            Violation(
                ViolationKind.PROTECTED_CONTENT,
                "Protected document content changed during remediation",
                decision.kind.id,
            )
        )


def _postconditions(
    document: OdfDocument,
    before: ProtectedPackage,
    opaque_before: tuple[tuple[str, str], ...],
    *,
    state: _Execution,
) -> SchemaMeasurement | None:
    if not state.usable:
        return None
    if not before.preserved(ProtectedPackage.capture(document), state.allowance):
        state.violations.append(
            Violation(
                ViolationKind.PROTECTED_CONTENT,
                "Protected document content changed during remediation",
            )
        )
    if opaque_payloads(document) != opaque_before:
        state.violations.append(
            Violation(
                ViolationKind.OPAQUE_RESOURCE,
                "Opaque document resources changed during remediation",
            )
        )
    return measure_schema(document)


def _schema_check(
    before: SchemaResult, after: SchemaMeasurement | None
) -> tuple[SchemaChange, Violation | None]:
    if after is None:
        return SkippedSchemaCheck(None), None
    candidate = after.summary
    if not isinstance(candidate, MeasuredSchema):
        return SkippedSchemaCheck(candidate), None
    new = regressions(before, after.result) if before.available else after.result.messages()
    count = sum(len(messages) for messages in new.values())
    check = CompletedSchemaCheck(candidate, count)
    if not count:
        return check, None
    messages = "; ".join(
        f"{member}: {message}" for member, found in new.items() for message in found
    )
    reason = (
        "Remediation introduced ODF schema violations"
        if before.available
        else (
            "The source's ODF version has no bundled schema, so the result must "
            f"validate against ODF {candidate.version} outright"
        )
    )
    return check, Violation(ViolationKind.SCHEMA_REGRESSION, reason + ": " + messages)


def _require_consistent_kind(document: OdfDocument, source: Path) -> None:
    detection = document.detection
    kind = detection.kind
    if kind is None:
        return  # refused earlier, with its own message
    if detection.manifest_media_type not in {None, detection.media_type}:
        msg = f"{source.name}: manifest and mimetype disagree about the kind; nothing was written."
        raise PackageError(msg)
    if kind.body_element is not None and detection.body_element != kind.body_element:
        msg = (
            f"{source.name}: the body is {detection.body_element!r}, not the "
            f"{kind.body_element!r} its media type promises; nothing was written."
        )
        raise PackageError(msg)


def _check_edit_accounting(
    decision: Decision, outcomes: Sequence[Outcome], changed: frozenset[str]
) -> str | None:
    applied = any(o.status is Status.APPLIED for o in outcomes)
    if applied != bool(changed) and not any(o.status is Status.FAILED for o in outcomes):
        return (
            f"Internal error: decision {decision.kind.id!r} reported "
            f"{'a change' if applied else 'no change'} but changed {len(changed)} XML member(s)."
        )

    return None
