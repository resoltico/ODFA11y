# SPDX-License-Identifier: AGPL-3.0-only
"""Annotated file and decision projections derived from the kind catalogue."""

from collections.abc import Mapping
from dataclasses import dataclass, field, make_dataclass
from typing import Literal, Protocol, cast

from odfa11y.contracts import fields_of, mapping_contract
from odfa11y.contracts.types import runtime_union
from odfa11y.decisions import Decision, DecisionKind, DecisionScope
from odfa11y.decisions.decision import QuestionContext
from odfa11y.errors import PlanError
from odfa11y.plans.fidelity import FidelityPolicy, Pagination
from odfa11y.plans.model import Plan, PlanHeader, UnansweredDecision
from odfa11y.targets import Fingerprint, Target, TargetPath


@dataclass(frozen=True, slots=True)
class PlanFile:
    """The source binding, decision tables and fidelity policy in a plan file."""

    plan: PlanHeader
    decisions: Mapping[str, object] = field(default_factory=dict)
    fidelity: FidelityPolicy = field(default_factory=Pagination.SAME)


class _TargetBinding(Protocol):
    @property
    def fingerprint(self) -> Fingerprint: ...


@dataclass(frozen=True, slots=True)
class UnansweredDocument:
    """An explicitly unanswered document question."""

    unanswered: Literal[True]


@dataclass(frozen=True, slots=True)
class UnansweredTarget:
    """An advisory target fingerprint without an active answer."""

    unanswered: Literal[True]
    fingerprint: str | None = None


@dataclass(frozen=True, slots=True)
class DeclinedDocument:
    declined: Literal[True]


@dataclass(frozen=True, slots=True)
class DeclinedTarget:
    declined: Literal[True]
    fingerprint: Fingerprint


def target_answer(kind: DecisionKind) -> type[object]:
    return make_dataclass(
        kind.answer_type.__name__ + "Target",
        [("fingerprint", Fingerprint)],
        bases=(kind.answer_type,),
        frozen=True,
        slots=True,
        kw_only=True,
    )


def file_contract(kinds: Mapping[str, DecisionKind]) -> type[PlanFile]:
    tables = {
        kind.id: runtime_union((kind.answer_type, UnansweredDocument, DeclinedDocument))
        if kind.scope is DecisionScope.DOCUMENT
        else dict.__class_getitem__((
            TargetPath,
            runtime_union((target_answer(kind), UnansweredTarget, DeclinedTarget)),
        ))
        for kind in kinds.values()
    }
    decisions = mapping_contract("PlanDecisions", tables, total=False)
    contract = make_dataclass(
        "PlanFile",
        [("decisions", decisions, field(default_factory=dict))],
        bases=(PlanFile,),
        frozen=True,
        slots=True,
        module=__name__,
    )
    # make_dataclass's return annotation cannot express its explicit PlanFile base.
    return cast("type[PlanFile]", contract)


def decision_contract(kinds: Mapping[str, DecisionKind], *, open_decision: bool) -> object:
    variants = []
    for kind in kinds.values():
        fields = {
            "kind_id": Literal.__getitem__((kind.id,)),
            "target": Target if kind.scope is DecisionScope.TARGET else type(None),
        }
        if open_decision:
            fields |= {
                "current": Mapping[str, object],
                "rule_ids": tuple[str, ...],
                "context": QuestionContext | None,
            }
        else:
            fields["answer"] = kind.answer_type
        variants.append(mapping_contract(kind.answer_type.__name__ + "Decision", fields))
    if not variants:
        return mapping_contract("NoDecisions", {})
    return runtime_union(tuple(variants))


def to_file(plan: Plan) -> PlanFile:
    tables: dict[str, object] = {}
    for decision in plan.decisions:
        if decision.target is None:
            tables[decision.kind.id] = decision.answer
            continue
        values = {
            field.name: getattr(decision.answer, field.name)
            for field in fields_of(decision.kind.answer_type)
        }
        entry = target_answer(decision.kind)(**values, fingerprint=decision.target.fingerprint)
        group = cast(dict[str, object], tables.setdefault(decision.kind.id, {}))
        group[decision.target.path] = entry
    for question in plan.unanswered:
        if question.path is None:
            tables[question.kind_id] = (
                DeclinedDocument(True) if question.declined else UnansweredDocument(True)
            )
        else:
            group = cast(dict[str, object], tables.setdefault(question.kind_id, {}))
            if question.declined:
                if question.fingerprint is None:
                    message = "A declined target requires its reviewed fingerprint."
                    raise PlanError(message)
                group[question.path] = DeclinedTarget(True, Fingerprint(question.fingerprint))
            else:
                group[question.path] = UnansweredTarget(True, question.fingerprint)
    return PlanFile(plan.header, tables, plan.fidelity)


def from_file(record: PlanFile, kinds: Mapping[str, DecisionKind]) -> Plan:
    decisions = []
    unanswered = []
    problems = []
    for kind_id, payload in record.decisions.items():
        kind = kinds[kind_id]
        if kind.scope is DecisionScope.DOCUMENT:
            if isinstance(payload, (UnansweredDocument, DeclinedDocument)):
                unanswered.append(
                    UnansweredDecision(kind, None, declined=isinstance(payload, DeclinedDocument))
                )
                continue
            decisions.append(Decision._decoded(kind, None, payload))
            continue
        for path, entry in cast(Mapping[TargetPath, object], payload).items():
            if isinstance(entry, (UnansweredTarget, DeclinedTarget)):
                unanswered.append(
                    UnansweredDecision(
                        kind, path, entry.fingerprint, isinstance(entry, DeclinedTarget)
                    )
                )
                continue
            fields = {
                field.name: getattr(entry, field.name) for field in fields_of(kind.answer_type)
            }
            answer = kind.answer_type(**fields)
            try:
                target = Target(path, cast(_TargetBinding, entry).fingerprint)
                decisions.append(Decision._decoded(kind, target, answer))
            except PlanError as error:
                problems.append(f"{kind_id}.{path}: {error}")
    if problems:
        message = "Plan targets could not be bound"
        raise PlanError(message, problems=tuple(problems))
    return Plan._decoded(record.plan, tuple(decisions), record.fidelity, tuple(unanswered))
