# SPDX-License-Identifier: AGPL-3.0-only
"""Failure facts shared by retained run and batch contracts."""

from dataclasses import dataclass
from typing import Literal, cast, get_args

from odfa11y.errors import Failure, Remedy, RemedyAction

RecordedAction = Literal[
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
class RecordedRemedy(Remedy):
    """The stable recovery vocabulary admitted by retained evidence records."""

    action: RecordedAction


@dataclass(frozen=True, slots=True)
class RecordedFailure(Failure):
    """Retain diagnostics independently of application recovery controls."""

    remedy: RecordedRemedy | None = None

    @classmethod
    def observe(cls, failure: Failure) -> RecordedFailure:
        remedy = failure.remedy
        retained = (
            RecordedRemedy(cast(RecordedAction, remedy.action), remedy.target, remedy.detail)
            if remedy is not None and remedy.action in get_args(RecordedAction)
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
