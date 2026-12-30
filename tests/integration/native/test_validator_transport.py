# SPDX-License-Identifier: AGPL-3.0-only
"""Real validator reports require EOF on their XML stream before interpretation."""

import shlex
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from odfa11y.api import Crashed, PdfTarget, Plan, Profile, Tools, audit, run, verify_evidence
from odfa11y.progress import Stage
from odfa11y.report.model import ReportKind
from tests.fixtures.writer import make_minimal_odt


def _hold_stream(directory: Path, binary: str, redirect: str) -> Path:
    executable = shlex.quote(binary)
    launcher = directory / "validator"
    launcher.parent.mkdir()
    launcher.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "--version" ]; then exec {executable} "$@"; fi\n'
        f'{executable} "$@"\n'
        "status=$?\n"
        f"sleep 20 {redirect} &\n"
        'exit "$status"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o700)
    return launcher


@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX inherited descriptors")
@pytest.mark.usefixtures("required_verapdf")
def test_real_validation_refuses_held_stdout_and_accepts_held_diagnostics(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    office = external_tool("soffice", "libreoffice")
    validator = external_tool("verapdf")
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = Plan.for_source(source)
    clean = tmp_path / "clean"
    assert run(
        source,
        plan,
        clean,
        profile=Profile.PRODUCTION,
        tools=Tools(soffice=office, verapdf=validator),
    ).passed
    pdf = clean / "remediated.pdf"
    assert (clean / "verapdf.xml").is_file()

    only_diagnostics = _hold_stream(tmp_path / "diagnostics", validator, ">/dev/null")
    accepted = audit(pdf, tools=Tools(verapdf=only_diagnostics), pdf_target=PdfTarget.UA1)
    assert accepted.outcome_kind == "passed"
    assert [report.kind for report in accepted.reports] == [
        ReportKind.PDF,
        ReportKind.PDF_VALIDATION,
    ]

    held_stdout = _hold_stream(tmp_path / "stdout", validator, "2>/dev/null")
    tools = Tools(soffice=office, verapdf=held_stdout)
    rejected = audit(pdf, tools=tools, pdf_target=PdfTarget.UA1)
    assert rejected.outcome_kind == "execution-failure"
    assert [report.kind for report in rejected.reports] == [ReportKind.PDF]
    (failed_input,) = rejected.failures
    assert failed_input.error is not None
    assert "confirmed EOF" in failed_input.error.message

    evidence = tmp_path / "failed"
    failed = run(source, plan, evidence, profile=Profile.PRODUCTION, tools=tools)
    assert failed.outcome_kind == "execution-failure"
    stages = {stage.name: stage for stage in failed.stages}
    outcome = stages[Stage.VALIDATE_PDF].outcome
    assert isinstance(outcome, Crashed)
    assert "confirmed EOF" in outcome.error.message
    assert stages[Stage.AUDIT_PDF].outcome.status == "passed"
    assert stages[Stage.FIDELITY].outcome.status == "passed"
    assert (evidence / "remediated.pdf").is_file()
    assert not (evidence / "verapdf.xml").exists()
    checked = verify_evidence(evidence)
    assert checked.completeness == "passed"
    assert checked.disposition == "blocked"
