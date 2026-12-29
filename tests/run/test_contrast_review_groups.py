# SPDX-License-Identifier: AGPL-3.0-only
"""Contrast review keys count only below-minimum and unmeasured observations."""

import pytest

from odfa11y.run.questions import ArtifactRole, ReviewGroup, report_questions


@pytest.mark.parametrize("role", ["source", "pdf"])
@pytest.mark.parametrize("pending_count", [64, 65, 66])
def test_group_scope_uses_report_positions_including_passes(
    role: ArtifactRole, pending_count: int
) -> None:
    below = {"state": "measured", "result": "below", "ratio": 2.0, "minimum": 4.5}
    meets = {"state": "measured", "result": "meets", "ratio": 7.0, "minimum": 4.5}
    unmeasured = {"state": "unmeasured", "reason": "Unknown background."}
    findings = [
        row | {"location": f"position {index}"}
        for index, row in enumerate([below] * 64 + [meets, unmeasured, meets, below, meets], 1)
        if index <= {64: 65, 65: 67, 66: 69}[pending_count]
    ]
    report = {"facts": [{"producer": "text-contrast", "contrast": findings}]}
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
        assert [index for index, _ in group.observations] == positions
        assert "Unknown background." in group.observations[0][1]
        assert report_questions(role, report) == questions
