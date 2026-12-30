# SPDX-License-Identifier: AGPL-3.0-only
"""Invocation provenance, preparation deadlines and optional publication outcomes."""

import errno
import json
from dataclasses import replace
from pathlib import Path

import pytest

from odfa11y import api, publish
from odfa11y.budget import Budget, BudgetExceeded
from odfa11y.cli import main
from odfa11y.progress import ProgressEvent, Step, StepState
from odfa11y.run import record
from odfa11y.tool_identity import ToolIdentity
from tests.fixtures.native import native_fakes
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import assert_cli_schema, assert_record_schema, cli_payload
from tests.fixtures.writer import make_minimal_odt


def test_run_provenance_matches_sealed_record_after_caller_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    output = tmp_path / "evidence"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("LC_NUMERIC", "C")
    result = api.run(source, api.Plan.for_source(source), output, profile=api.Profile.SOURCE)
    original = result.as_dict()
    sealed = json.loads((output / "run.json").read_text())
    assert sealed["environment"]["LANG"] == "en_US.UTF-8"
    assert sealed["environment"]["LC_NUMERIC"] == "C"
    monkeypatch.setenv("LANG", "C")
    monkeypatch.delenv("LC_NUMERIC")
    monkeypatch.setenv("ODFA11Y_PROFILE", "production")
    monkeypatch.setattr(record.platform, "platform", lambda: "changed host")
    monkeypatch.setattr(record.metadata, "version", lambda _name: "99")
    monkeypatch.setattr(record, "provenance", lambda: {})
    assert result.as_dict() == original
    for field in ("environment", "odfa11y", "python", "platform", "libraries", "schemas"):
        assert original[field] == sealed[field]


@pytest.mark.parametrize("expires_during_lookup", [False, True])
def test_discovery_uses_the_remaining_preparation_deadline(expires_during_lookup: bool) -> None:
    instant = 0.0
    timeouts = []

    def locate(_requested) -> str:
        nonlocal instant
        instant = 2.0 if expires_during_lookup else 0.75
        return "office"

    def version(_executable: str, *, timeout: float, env=None) -> ToolIdentity:
        nonlocal instant
        timeouts.append(timeout)
        instant = 1.0
        return ToolIdentity("LibreOffice", "26.8.4.1")

    budget = Budget(wall_time=1, _clock=lambda: instant)
    native = replace(native_fakes(), locate=locate, identify=version)
    with pytest.raises(BudgetExceeded):
        api.Tools(timeout=99).resolve(libreoffice=True, native_tools=native, budget=budget)
    assert timeouts == ([] if expires_during_lookup else [0.25])


def test_native_discovery_and_execution_share_locale_captured_before_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "evidence"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.delenv("LC_ALL", raising=False)
    native = native_fakes()
    observed = []

    def preparing(event: ProgressEvent) -> None:
        if (event.step, event.state) == (Step.PREPARE, StepState.RUNNING):
            monkeypatch.setenv("LANG", "C")
            monkeypatch.setenv("LC_ALL", "C")

    def office_version(executable, *, timeout, env=None):
        assert env is not None
        observed.append(("office-version", env["LANG"], env.get("LC_ALL")))
        return native.identify(executable, timeout=timeout)

    def validator_version(name, executable, arguments, *, timeout, env=None):
        assert env is not None
        observed.append(("validator-version", env["LANG"], env.get("LC_ALL")))
        return native.identify_validator(name, executable, arguments, timeout=timeout)

    def export(source, destination, settings):
        env = settings.office.locale.child_environment()
        observed.append(("export", env["LANG"], env.get("LC_ALL")))
        return native.export(source, destination, settings)

    def validate(pdf, *, tool, **options):
        env = tool.locale.child_environment()
        observed.append(("validate", env["LANG"], env.get("LC_ALL")))
        return native.validate(pdf, tool=tool, **options)

    result = api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        observer=preparing,
        native_tools=replace(
            native,
            identify=office_version,
            identify_validator=validator_version,
            export=export,
            validate=validate,
        ),
    )
    assert result.outcome_kind == "passed"
    assert observed == [
        (phase, "en_US.UTF-8", None)
        for phase in ("office-version", "validator-version", "export", "export", "validate")
    ]


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_failed_private_report_identifies_and_preserves_the_sealed_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source))
    private = tmp_path / "private-report.xml"
    native = native_fakes()

    commit = publish._commit_file

    def deny(temporary: Path, destination: Path, *, replace: bool) -> None:
        if destination == private:
            raise PermissionError(errno.EACCES, "Private canary", destination)
        commit(temporary, destination, replace=replace)

    monkeypatch.setattr(publish, "_commit_file", deny)
    bundle = tmp_path / "api-evidence"
    with pytest.raises(api.PrivateValidatorReportError) as failed:
        api.run(
            source,
            plan,
            bundle,
            profile=api.Profile.PRODUCTION,
            private_validator_report=private,
            native_tools=native,
        )
    outcome = failed.value.outcome
    assert_record_schema(outcome)
    assert outcome.evidence_status == "sealed"
    assert outcome.evidence_directory == str(bundle)
    assert outcome.evidence_outcome == failed.value.record.outcome_kind == "passed"
    assert outcome.outcome_kind == "execution-failure"
    checked = api.verify_evidence(bundle)
    assert checked.integrity == checked.run_format == checked.completeness == "passed"
    assert checked.disposition == "incomplete"
    assert not private.exists()

    cli_bundle = tmp_path / "cli-evidence"
    status = main(
        [
            *(["--json"] if output_format == "json" else []),
            "run",
            str(source),
            "--plan",
            str(plan),
            "--output-dir",
            str(cli_bundle),
            "--profile",
            "production",
            "--private-validator-report",
            str(private),
        ],
        native_tools=native,
    )
    response = capsys.readouterr()
    assert status == 3
    assert api.verify_evidence(cli_bundle).completeness == "passed"
    if output_format == "json":
        assert assert_cli_schema(response.out)["outcome_kind"] == "execution-failure"
        result = cli_payload(response.out)
        assert "outcome_kind" not in result
        assert result["kind"] == "run-output-failure"
        assert result["evidence_status"] == "sealed"
        assert result["evidence_directory"] == str(cli_bundle)
        assert result["evidence_outcome"] == "passed"
        assert result["failure"]["code"] == "private-validator-output-failed"
    else:
        assert "Primary evidence: sealed (exit 0)." in response.out
        (verdict,) = [line for line in response.out.splitlines() if line.startswith("Run exit")]
        assert verdict.startswith("Run exit 3.")

        assert "Private validator report publication failed." in " ".join(response.err.split())
    assert str(private) not in response.out + response.err
    assert "Private canary" not in response.out + response.err
