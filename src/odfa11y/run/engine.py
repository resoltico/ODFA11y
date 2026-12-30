# SPDX-License-Identifier: AGPL-3.0-only
"""Execute the stage table and derive an immutable record from completed outcomes."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from odfa11y.evidence.redact import Redactor
from odfa11y.remediate.result import PublicationState
from odfa11y.run.publication import publish_evidence
from odfa11y.run.record import RunRecord
from odfa11y.run.review_plan import RunReview
from odfa11y.run.stages import STAGES, run_stage
from odfa11y.run.state import RunState


def execute(
    state: RunState, target: Path, *, render_review: Callable[[RunReview, Redactor], str]
) -> RunRecord:
    source_detection = state.document.detection
    stages = []
    for spec in STAGES:
        state, result = run_stage(spec, state)
        stages.append(result)
    if state.candidate_path is not None:
        stages = [
            replace(
                stage,
                remediation=replace(
                    stage.remediation,
                    intent="evidence",
                    publication=PublicationState.SEALED_CANDIDATE,
                    _destination=target / state.candidate_path.name,
                ),
            )
            if stage.remediation is not None
            else stage
            for stage in stages
        ]
    return publish_evidence(state, target, source_detection, tuple(stages), render_review)
