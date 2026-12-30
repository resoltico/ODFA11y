# SPDX-License-Identifier: AGPL-3.0-only
"""Exit aggregation honors severity across inputs, stages and batch items."""

import importlib
from itertools import permutations
lazy from collections.abc import Iterator
lazy from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from odfa11y.batch.record import BatchRecord
from odfa11y.cli import main
from odfa11y.cli.exit_codes import command_exit
from odfa11y.errors import PlanError, ToolFailure
from odfa11y.report import Report
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from odfa11y.status import OutcomeKind, Profile, combine_statuses
from tests.fixtures.records import batch_item
from tests.fixtures.schema import read_schema


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], 0),
        ([0, 1], 1),
        ([1, 2], 2),
        ([2, 4], 4),
        ([4, 3], 3),
        ([3, 4], 3),
    ],
)
def test_exit_precedence_is_independent_of_numeric_order(
    statuses: list[int], expected: int
) -> None:
    typed = tuple(OutcomeKind)[0:5]
    assert command_exit(combine_statuses(typed[n] for n in statuses)) == expected
    batch = BatchRecord(
        profile=Profile.PRODUCTION,
        items=tuple(batch_item(str(i), status) for i, status in enumerate(statuses)),
    )
    assert command_exit(batch.outcome_kind) == expected


def test_batch_result_and_bound_summary_own_separate_typed_contracts() -> None:
    result = BatchRecord(profile=Profile.SOURCE, items=(batch_item("one", 0),))
    identity = "ab" * 32
    summary = result.summary(identity)
    live_payload, summary_payload = result.as_dict(), summary.as_dict()
    live_validator = Draft202012Validator(read_schema("batch-result"))
    summary_validator = Draft202012Validator(read_schema("batch"))

    assert result.schema_version == live_payload["schema_version"] == 4
    assert summary.schema_version == summary_payload["schema_version"] == 4
    assert summary_payload["journal_sha256"] == identity
    assert summary_payload["items"] == live_payload["items"]
    live_validator.validate(live_payload)
    summary_validator.validate(summary_payload)
    assert not live_validator.is_valid(summary_payload)
    assert not summary_validator.is_valid(live_payload)
    assert not summary_validator.is_valid({**summary_payload, "journal_sha256": "bad"})


def test_every_input_order_retains_execution_failure() -> None:
    for statuses in permutations(tuple(OutcomeKind)):
        assert combine_statuses(statuses) is OutcomeKind.EXECUTION_FAILURE


@pytest.mark.parametrize("execution_failure", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_multi_input_audit_aggregates_usage_findings_and_execution_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    execution_failure: bool,
    reverse: bool,
) -> None:
    def audit(source: Path, **_options: object) -> Iterator[Report]:
        if source.name == "invalid":
            msg = "Invalid plan or policy"
            raise PlanError(msg)
        if source.name == "unreadable":
            msg = "Unreadable input"
            raise ToolFailure(msg)
        report = Report(kind=ReportKind.ODF, subject="source")
        report.raise_(rules.META001)
        yield report

    monkeypatch.setattr(
        importlib.import_module("odfa11y.application.audit"), "audit_document", audit
    )
    sources = ["invalid", "findings"]
    if execution_failure:
        sources.append("unreadable")
    if reverse:
        sources.reverse()
    assert main(["--json", "audit", *sources]) == (3 if execution_failure else 4)
    captured = capsys.readouterr()
    assert rules.META001.id in captured.out
    assert not captured.err
    assert "Invalid plan or policy" in captured.out
