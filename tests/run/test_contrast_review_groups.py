# SPDX-License-Identifier: AGPL-3.0-only
"""Contrast review keys count only below-minimum and unmeasured observations."""

import pytest

from odfa11y.contrast import ContrastMeasurements, MeasuredContrast, UnmeasuredContrast
from odfa11y.report.model import ReportKind
from odfa11y.run.ledger import ReportObservation
from odfa11y.run.questions import ReviewGroup, report_questions
from odfa11y.run.record import QuestionArtifact


@pytest.mark.parametrize("role", [QuestionArtifact.SOURCE, QuestionArtifact.PDF])
@pytest.mark.parametrize("pending_count", [64, 65, 66])
def test_group_scope_uses_report_positions_including_passes(
    role: QuestionArtifact, pending_count: int
) -> None:
    below = MeasuredContrast("Low contrast", 2.0, 4.5, "below")
    meets = MeasuredContrast("High contrast", 7.0, 4.5, "meets")
    unmeasured = UnmeasuredContrast("No background", "Unknown background.")
    observations = (below,) * 64 + (meets, unmeasured, meets, below, meets)
    viewed = observations[: {64: 65, 65: 67, 66: 69}[pending_count]]
    report = ReportObservation(ReportKind.PDF, (ContrastMeasurements(contrast=viewed),), (), ())
    groups: list[ReviewGroup] = []
    questions = report_questions(role, report, groups=groups)
    assert len(questions) == 64 + int(pending_count > 64)
    assert [item.key for item in questions[:64]] == [f"contrast.{n}" for n in range(1, 65)]
    if pending_count == 64:
        assert groups == []
    else:
        (group,) = groups
        positions = [66, 68][: pending_count - 64]
        assert group.question == questions[-1]
        assert group.question.id == (
            f"{role}.contrast.remaining.66.{positions[-1]}.{len(positions)}"
        )
        assert [row.position for row in group.observations] == positions
        assert "Unknown background." in group.observations[0].text
        assert report_questions(role, report) == questions
