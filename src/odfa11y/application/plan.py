# SPDX-License-Identifier: AGPL-3.0-only
"""Plan application use case."""

from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import translate_io
from odfa11y.audit import prepare_plan
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, JsonValue, record_dict
from odfa11y.odf import OdfDocument
from odfa11y.plans import Plan, render_reviewed_plan
from odfa11y.publish import publish_bytes, require_distinct
from odfa11y.remediate.catalogue import load_plan
from odfa11y.remediate.compile import compile_decisions
from odfa11y.remediate.execute import require_remediable
from odfa11y.report import Report, outcome_kind, render_json
from odfa11y.status import OutcomeKind


@dataclass(frozen=True, slots=True)
class PlanResult:
    """A source report and its bound disabled-answer template when planning is possible."""

    schema_version: Literal[2] = field(default=2, init=False)

    report: Report
    template: str | None

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Whether a reviewable plan was prepared."""
        return OutcomeKind.PASSED if self.template is not None else outcome_kind([self.report])

    def as_dict(self) -> JsonObject:
        """Serialize the use case's result contract."""
        return record_dict(self)


@translate_io
def plan(
    source: str | Path,
    *,
    include_all: bool = False,
    destination: str | Path | None = None,
    replace: bool = False,
) -> PlanResult:
    """Prepare source-bound questions and optionally write a new UTF-8 plan."""
    report, template = prepare_plan(source, include_all=include_all)
    if template is not None and destination is not None:
        destination = Path(destination)
        require_distinct(Path(source), destination)
        encoded = template.encode("utf-8")
        publish_bytes(destination, encoded, replace=replace)
    return PlanResult(report, template)


@dataclass(frozen=True, slots=True)
class PlanCheck:
    """A read-only check that the plan's answers compile for the captured source."""

    schema_version: Literal[1] = field(default=1, init=False)
    answered: int
    unanswered: int
    declined: int

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Return the status of completed compilation."""
        return OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the plan-check result."""
        return record_dict(self)


@translate_io
def check_plan(source: str | Path, review: Plan | str | Path) -> PlanCheck:
    """Bind and compile the reviewed answers without applying any decision."""
    source = Path(source)
    with capture_source(source) as captured:
        document = OdfDocument.open(captured.path)
        require_remediable(document, source)
        if not isinstance(review, Plan):
            review = load_plan(review, document=document, source_sha256=captured.digest)
        decisions = compile_decisions(document, review, source_sha256=captured.digest)
        declined = sum(item.declined for item in review.unanswered)
        return PlanCheck(len(decisions), len(review.unanswered) - declined, declined)


@translate_io
def format_plan(
    path: str | Path, *, destination: str | Path | None = None, replace: bool = False
) -> str:
    """Render a parsed current-format plan canonically, without adding any answers."""
    parsed = load_plan(path)
    text = render_reviewed_plan(parsed)
    if destination is not None:
        destination = Path(destination)
        require_distinct(Path(path), destination)
        publish_bytes(destination, text.encode("utf-8"), replace=replace)
    return text


def _answer_lines(plan: Plan) -> list[str]:
    answers: dict[str, JsonValue] = {}
    for decision in plan.decisions:
        label = (
            f"{decision.kind.id} @ {decision.target.path}" if decision.target else decision.kind.id
        )
        answers[label] = record_dict(decision)
    return render_json(answers).splitlines(keepends=True)


@dataclass(frozen=True, slots=True)
class PlanDiff:
    """An answer delta and both source bindings, without implicit acceptance."""

    schema_version: Literal[1] = field(default=1, init=False)
    before_sha256: str
    after_sha256: str
    answer_diff: str

    def as_dict(self) -> JsonObject:
        """Serialize the plan difference."""
        return record_dict(self)


@translate_io
def diff_plans(before: str | Path, after: str | Path) -> PlanDiff:
    """Compare explicit answers of two supported plans, including target bindings."""
    left, right = load_plan(before), load_plan(after)
    return answer_delta(left, right)


def answer_delta(left: Plan, right: Plan) -> PlanDiff:
    """Compare two parsed answer sets without rebinding either source."""
    return PlanDiff(
        left.header.source.sha256,
        right.header.source.sha256,
        "".join(unified_diff(_answer_lines(left), _answer_lines(right), "before", "after")),
    )
