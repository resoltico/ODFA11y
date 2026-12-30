# SPDX-License-Identifier: AGPL-3.0-only
"""Plan application use case."""

from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path
from typing import Literal

from odfa11y.application.io_errors import FileTarget, translate_io
from odfa11y.application.report_output import (
    TOML_MEDIA_TYPE,
    ArtifactRepresentation,
    deliver_artifact,
)
from odfa11y.audit import prepare_plan
from odfa11y.capture import capture_source
from odfa11y.contracts import JsonObject, JsonProperty, JsonValue, record_dict
from odfa11y.errors import IoFailure
from odfa11y.odf import OdfDocument
from odfa11y.plans import Plan, render_reviewed_plan
from odfa11y.remediate.catalogue import load_plan
from odfa11y.remediate.compile import compile_decisions
from odfa11y.remediate.execute import require_remediable
from odfa11y.report import Report, outcome_kind, render_json
from odfa11y.status import OutcomeKind


@dataclass(frozen=True, slots=True)
class PlanResult:
    """A source report and its bound disabled-answer template when planning is possible."""

    schema_version: Literal[3] = field(default=3, init=False)

    report: Report
    representation: ArtifactRepresentation | None

    @property
    def template(self) -> str | None:
        """The UTF-8 plan template when in-memory output was requested."""
        data = self.representation.payload if self.representation is not None else None
        return data.decode("utf-8") if data is not None else None

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Whether a reviewable plan was prepared and delivered as requested."""
        if self.representation is None:
            return outcome_kind([self.report])
        return self.representation.outcome_kind

    def as_dict(self) -> JsonObject:
        """Serialize the use case's result contract."""
        return record_dict(self)


def _represent_plan(
    text: str, output: FileTarget | None, source: Path, checkpoint: Callable[[], None] | None
) -> ArtifactRepresentation:
    try:
        payload = text.encode("utf-8")
    except UnicodeError:
        failure = IoFailure("The plan representation could not be encoded as UTF-8.")
        return ArtifactRepresentation(TOML_MEDIA_TYPE, failure.as_record())
    return deliver_artifact(payload, TOML_MEDIA_TYPE, output, (source,), checkpoint=checkpoint)


@translate_io
def plan(
    source: str | Path,
    *,
    include_all: bool = False,
    output: FileTarget | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> PlanResult:
    """Prepare source-bound questions and deliver a complete UTF-8 plan."""
    source = Path(source)
    if output is not None:
        output.check((source,))
    report, template = prepare_plan(source, include_all=include_all, checkpoint=checkpoint)
    return PlanResult(
        report,
        _represent_plan(template, output, source, checkpoint) if template is not None else None,
    )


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
def check_plan(
    source: str | Path, review: Plan | str | Path, *, checkpoint: Callable[[], None] | None = None
) -> PlanCheck:
    """Bind and compile the reviewed answers without applying any decision."""
    source = Path(source)
    with capture_source(source, checkpoint=checkpoint) as captured:
        document = OdfDocument.open(captured.path)
        require_remediable(document, source)
        if not isinstance(review, Plan):
            review = load_plan(
                review, document=document, source_sha256=captured.digest, checkpoint=checkpoint
            )
        decisions = compile_decisions(
            document, review, source_sha256=captured.digest, checkpoint=checkpoint
        )
        declined = sum(item.declined for item in review.unanswered)
        return PlanCheck(len(decisions), len(review.unanswered) - declined, declined)


@dataclass(frozen=True, slots=True)
class FormattedPlan:
    """Canonical representation and delivery of a current-format reviewed plan."""

    representation: ArtifactRepresentation
    schema_version: Literal[1] = field(default=1, init=False)

    @JsonProperty
    def outcome_kind(self) -> OutcomeKind:
        """Return the representation and delivery outcome."""
        return self.representation.outcome_kind

    def as_dict(self) -> JsonObject:
        """Serialize the canonical formatting result."""
        return record_dict(self)


@translate_io
def format_plan(
    path: str | Path,
    *,
    output: FileTarget | None = None,
    checkpoint: Callable[[], None] | None = None,
) -> FormattedPlan:
    """Render a parsed current-format plan canonically, without adding any answers."""
    path = Path(path)
    if output is not None:
        output.check((path,))
    reviewed = load_plan(path, checkpoint=checkpoint)
    if checkpoint is not None:
        checkpoint()
    return FormattedPlan(_represent_plan(render_reviewed_plan(reviewed), output, path, checkpoint))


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

    @property
    def outcome_kind(self) -> OutcomeKind:
        """Report completion of the requested comparison, independent of answer acceptance."""
        return OutcomeKind.PASSED

    def as_dict(self) -> JsonObject:
        """Serialize the plan difference."""
        return record_dict(self)


@translate_io
def diff_plans(
    before: str | Path, after: str | Path, *, checkpoint: Callable[[], None] | None = None
) -> PlanDiff:
    """Compare explicit answers of two supported plans, including target bindings."""
    left = load_plan(before, checkpoint=checkpoint)
    right = load_plan(after, checkpoint=checkpoint)
    if checkpoint is not None:
        checkpoint()
    return answer_delta(left, right)


def answer_delta(left: Plan, right: Plan) -> PlanDiff:
    """Compare two parsed answer sets without rebinding either source."""
    return PlanDiff(
        left.header.source.sha256,
        right.header.source.sha256,
        "".join(unified_diff(_answer_lines(left), _answer_lines(right), "before", "after")),
    )
