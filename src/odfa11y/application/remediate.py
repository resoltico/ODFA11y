# SPDX-License-Identifier: AGPL-3.0-only
"""Preview reviewed source edits or atomically publish a verified candidate."""

import shutil
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from odfa11y.application.io_errors import FileTarget, translate_io
from odfa11y.capture import capture_source
from odfa11y.errors import Failure, IoFailure, OdfA11yError
from odfa11y.odf import OdfDocument
from odfa11y.plans import Plan
from odfa11y.publish import (
    CommittedOutputFailure,
    PublicationInterruption,
    PublicationSyncFailure,
    publish_file,
)
from odfa11y.remediate.candidate import Candidate, RefusedCandidate
from odfa11y.remediate.catalogue import load_plan
from odfa11y.remediate.compile import compile_decisions
from odfa11y.remediate.execute import execute_decisions, require_remediable
from odfa11y.remediate.result import PublicationState, RemediationResult
from odfa11y.status import OutcomeKind


@translate_io
def preview_remediation(source: str | Path, plan: Plan | str | Path) -> RemediationResult:
    """Apply edits in memory and return the shared edit and guard observations."""
    with _candidate(Path(source), plan) as candidate:
        return candidate.result


@translate_io
def publish_remediation(
    source: str | Path, plan: Plan | str | Path, *, output: FileTarget
) -> RemediationResult:
    """Publish a verified candidate at a destination distinct from the source and plan."""
    source = Path(source)
    inputs = (source,) if isinstance(plan, Plan) else (source, Path(plan))
    output.check(inputs)
    with _candidate(source, plan) as candidate:
        return finish_candidate(candidate, output, inputs)


@contextmanager
def _candidate(source: Path, plan: Plan | str | Path) -> Generator[Candidate | RefusedCandidate]:
    with capture_source(source) as captured:
        document = OdfDocument.open(captured.path)
        require_remediable(document, source)
        if not isinstance(plan, Plan):
            plan = load_plan(plan, document=document, source_sha256=captured.digest)
        decisions = compile_decisions(document, plan, source_sha256=captured.digest)
        yield execute_decisions(document, source, decisions, plan=plan)


def finish_candidate(
    candidate: Candidate | RefusedCandidate, output: FileTarget, inputs: tuple[Path, ...]
) -> RemediationResult:
    """Preserve edit and guard observations across every publication outcome."""
    if isinstance(candidate, RefusedCandidate):
        return replace(candidate.result, intent="publish")
    destination = output.destination
    state = PublicationState.NOT_PUBLISHED
    failure = None
    try:
        with tempfile.TemporaryDirectory(prefix="odfa11y-candidate-") as temporary:
            path = candidate.materialize(Path(temporary) / destination.name)

            def write(stream) -> None:
                with path.open("rb") as staged:
                    shutil.copyfileobj(staged, stream)

            publish_file(
                destination, write, replace=output.replace, recheck=lambda: output.check(inputs)
            )
            state = PublicationState.PUBLISHED
    except PublicationSyncFailure as error:
        state, failure = PublicationState.DURABILITY_UNCONFIRMED, error.as_record()
    except CommittedOutputFailure as error:
        state, failure = PublicationState.COMMITTED_SECONDARY_FAILURE, error.as_record()
    except PublicationInterruption as error:
        state = PublicationState.COMMITTED_SECONDARY_FAILURE
        failure = Failure("remediation-interrupted", str(error), OutcomeKind.EXECUTION_FAILURE)
    except (OdfA11yError, OSError) as exc:
        error = IoFailure.from_oserror(exc) if isinstance(exc, OSError) else exc
        failure = error.as_record()
        if state is PublicationState.PUBLISHED:
            state = PublicationState.COMMITTED_SECONDARY_FAILURE
    return replace(
        candidate.result,
        _destination=destination,
        intent="publish",
        publication=state,
        output_failure=failure,
    )
