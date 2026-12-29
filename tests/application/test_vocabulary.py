# SPDX-License-Identifier: AGPL-3.0-only
"""Core vocabulary and outcomes keep acceptance policy independent of presentation."""

import importlib
from enum import EnumType

import pytest

from odfa11y.errors import InvalidOption, OdfA11yError, RemedyAction
from odfa11y.report import Report, ReportKind
from odfa11y.rules import registry as rules
from odfa11y.status import (
    NotApplicable,
    OutcomeKind,
    Profile,
    Skipped,
    SkipReason,
    WarningPolicy,
    combine_statuses,
    gate_outcome,
)
from tests.fixtures.paths import REPOSITORY


def test_every_core_enum_member_has_a_meaning() -> None:
    seen = set()
    for path in (REPOSITORY / "src/odfa11y").rglob("*.py"):
        if path.name == "__main__.py" or "cli" in path.parts:
            continue
        name = ".".join(path.relative_to(REPOSITORY / "src").with_suffix("").parts)
        module = importlib.import_module(name.removesuffix(".__init__"))
        seen.update(
            value
            for value in vars(module).values()
            if isinstance(value, EnumType) and value.__module__.startswith("odfa11y.")
        )
    assert seen
    for enum_type in seen:
        for member in enum_type:
            assert isinstance(member.meaning, str), (enum_type, member)
            assert member.meaning.endswith("."), (enum_type, member)


def test_skipped_and_inapplicable_stages_do_not_change_exit_status() -> None:
    outcomes = [Skipped(SkipReason.PROFILE), NotApplicable("The family has no PDF export.")]
    assert (
        combine_statuses([OutcomeKind.ERRORS, *(o.outcome_kind(True) for o in outcomes)])
        == "errors"
    )
    assert combine_statuses(o.outcome_kind(True) for o in outcomes) == "passed"


def test_warning_only_report_respects_the_selected_profile() -> None:
    report = Report(ReportKind.ODF, "candidate.odt")
    report.raise_(rules.HEADING004)
    assert (
        gate_outcome(report, strict=WarningPolicy.STRICT.strict).outcome_kind(True)
        == "strict-warnings"
    )
    assert gate_outcome(report, strict=WarningPolicy.REVIEW.strict).outcome_kind(False) == "passed"


def test_unknown_profile_is_a_usage_error() -> None:
    with pytest.raises(InvalidOption) as caught:
        Profile.parse("verify")
    assert caught.value.outcome_kind == "usage-error"


def test_errors_declare_distinct_codes_and_statuses() -> None:
    errors = importlib.import_module("odfa11y.errors")
    classes = [
        value
        for value in vars(errors).values()
        if isinstance(value, type) and issubclass(value, OdfA11yError)
    ]
    assert len({error.code for error in classes}) == len(classes)
    assert all(isinstance(error.outcome_kind, OutcomeKind) for error in classes)
    assert RemedyAction.EMBED_RESOURCE.meaning


def test_profile_comparison_uses_assurance_order() -> None:
    assert Profile.SOURCE < Profile.PDF < Profile.PRODUCTION
    assert Profile.PRODUCTION >= Profile.PDF >= Profile.SOURCE
    assert sorted([Profile.PRODUCTION, Profile.SOURCE, Profile.PDF]) == [
        Profile.SOURCE,
        Profile.PDF,
        Profile.PRODUCTION,
    ]
