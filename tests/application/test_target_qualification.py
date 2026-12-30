# SPDX-License-Identifier: AGPL-3.0-only
"""Profile and native PDF target qualification across application inputs."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from odfa11y import api
from odfa11y.cli import main
from tests.fixtures.documents import make_flat
from tests.fixtures.native import native_fakes
from tests.fixtures.plans import plan_header
from tests.fixtures.schema import assert_cli_schema
from tests.fixtures.writer import make_minimal_odt

MATRIX = (
    ("source", "ua1", "inactive", "inactive-for-profile"),
    ("source", "ua2", "inactive", "inactive-for-profile"),
    ("source", "wt1a", "inactive", "inactive-for-profile"),
    ("source", "wt1r", "inactive", "inactive-for-profile"),
    ("pdf", "ua1", "active", None),
    ("pdf", "ua2", "unqualified", "native-pdf-target-requires-production"),
    ("pdf", "wt1a", "unqualified", "pdf-target-audit-only"),
    ("pdf", "wt1r", "unqualified", "pdf-target-audit-only"),
    ("production", "ua1", "active", None),
    ("production", "ua2", "qualification-required", "native-pdf-target-requires-qualified-stack"),
    ("production", "wt1a", "unqualified", "pdf-target-audit-only"),
    ("production", "wt1r", "unqualified", "pdf-target-audit-only"),
)


@pytest.fixture
def qualified_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "odfa11y.application.settings.platform",
        SimpleNamespace(system=lambda: "Darwin", machine=lambda: "arm64"),
    )


def _recorded_probe(calls: list[str | Path | None]) -> api.NativeTools:
    def locate(requested: str | Path | None) -> str:
        calls.append(requested)
        message = "Controlled probe after profile-target qualification."
        raise api.ToolUnavailable(message)

    return replace(native_fakes(), locate=locate)


def _paths(directory: Path) -> tuple[Path, Path, Path]:
    source = make_minimal_odt(directory / "source.odt")
    plan = directory / "plan.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    return source, plan, directory / "evidence"


@pytest.mark.usefixtures("qualified_host")
@pytest.mark.parametrize(("profile", "target", "state", "reason"), MATRIX)
@pytest.mark.parametrize("channel", ["flags", "environment", "toml"])
def test_cli_settings_explain_the_same_target_facts_as_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    profile: str,
    target: str,
    state: str,
    reason: str | None,
    channel: str,
) -> None:
    monkeypatch.delenv("ODFA11Y_PROFILE", raising=False)
    monkeypatch.delenv("ODFA11Y_PDF_TARGET", raising=False)
    options = []
    if channel == "flags":
        options = ["--profile", profile, "--pdf-target", target]
    elif channel == "environment":
        monkeypatch.setenv("ODFA11Y_PROFILE", profile)
        monkeypatch.setenv("ODFA11Y_PDF_TARGET", target)
    else:
        config = tmp_path / "workflow.toml"
        config.write_text(
            f'[workflow]\nprofile = "{profile}"\npdf_target = "{target}"\n', encoding="utf-8"
        )
        options = ["--config", str(config)]

    assert main(["--json", "config", "show", *options]) == 0
    settings = assert_cli_schema(capsys.readouterr().out)["payload"]
    assessment = settings["applicability"]["pdf_target"]
    assert (
        settings["origins"]["pdf_target"]
        == {"flags": "command-line", "environment": "environment", "toml": "config"}[channel]
    )
    assert assessment["state"] == state
    assert assessment["reason_code"] == reason
    assert assessment["active"] is (state != "inactive")

    source, plan, output = _paths(tmp_path)
    calls = []
    observed = main(
        ["--json", "run", str(source), "--plan", str(plan), "--output-dir", str(output), *options],
        native_tools=_recorded_probe(calls),
    )
    response = assert_cli_schema(capsys.readouterr().out)
    if state == "unqualified" or (state == "inactive" and channel == "flags"):
        assert observed == 4
        assert response["failure"]["code"] == reason
        assert response["failure"]["message"] == assessment["reason"]
        assert calls == []
        assert not output.exists()
    elif state == "inactive":
        assert observed == 0
        assert calls == []
        assert output.is_dir()
    else:
        assert observed == 3
        assert calls == [None]
        assert response["failure"]["code"] == "tool-unavailable"
        assert not output.exists()


@pytest.mark.usefixtures("qualified_host")
@pytest.mark.parametrize(("profile", "target", "state", "reason"), MATRIX)
def test_python_overrides_and_qualification_share_the_template(
    tmp_path: Path, profile: str, target: str, state: str, reason: str | None
) -> None:
    profile_value, target_value = api.Profile(profile), api.PdfTarget(target)
    settings = api.workflow_settings(
        overrides={"profile": profile_value, "pdf_target": target_value}
    )
    assessment = settings.applicability["pdf_target"]
    assert settings.origins["pdf_target"] == "python"
    assert assessment.state == state
    assert assessment.reason_code == reason

    source, plan, output = _paths(tmp_path)
    calls = []

    def run() -> api.RunRecord:
        return api.run(
            source,
            plan,
            output,
            profile=profile_value,
            pdf_target=target_value,
            native_tools=_recorded_probe(calls),
        )

    if state in {"inactive", "unqualified"}:
        with pytest.raises(api.WorkflowSettingRefusal) as failure:
            run()
        assert failure.value.assessment == assessment
        assert failure.value.as_record().code == reason
        assert calls == []
    else:
        with pytest.raises(api.ToolUnavailable):
            run()
        assert calls == [None]
    assert not output.exists()


@pytest.mark.parametrize("leaf", [("run",), ("batch", "run"), ("config", "show")])
def test_machine_help_names_native_choices_and_qualification_matrix(
    leaf: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--json", *leaf, "--help"]) == 0
    frame = assert_cli_schema(capsys.readouterr().out)
    target = next(item for item in frame["descriptor"]["arguments"] if item["id"] == "pdf_target")
    assert target["choices"] == ["ua1", "ua2"]
    for profile, value, state, reason in MATRIX:
        assessment = target["profile_constraints"][profile][value]
        assert assessment["state"] == state
        assert assessment["reason_code"] == reason
    text = " ".join(frame["text"].split())
    assert "source: no native target." in text
    assert "pdf: ua1." in text
    assert "production: ua1, ua2 (qualification required)." in text


def test_audit_help_has_standalone_validation_choices(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json", "audit", "--help"]) == 0
    frame = assert_cli_schema(capsys.readouterr().out)
    target = next(item for item in frame["descriptor"]["arguments"] if item["id"] == "pdf_target")
    assert target["choices"] == ["ua1", "ua2", "wt1a", "wt1r"]
    assert "profile_constraints" not in target


def test_unqualified_ua2_host_refuses_before_input_or_native_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "odfa11y.application.settings.platform",
        SimpleNamespace(system=lambda: "Linux", machine=lambda: "arm64"),
    )
    calls = []
    output = tmp_path / "unused-output"
    with pytest.raises(api.WorkflowSettingRefusal) as failure:
        api.batch(
            tmp_path / "missing-manifest.toml",
            output,
            profile=api.Profile.PRODUCTION,
            pdf_target=api.PdfTarget.UA2,
            native_tools=_recorded_probe(calls),
        )
    assert failure.value.as_record().code == "native-pdf-target-requires-qualified-stack"
    assert calls == []
    assert not output.exists()


@pytest.mark.usefixtures("qualified_host")
def test_unqualified_ua2_family_refuses_before_native_probe(tmp_path: Path) -> None:
    source = make_flat(tmp_path, "spreadsheet")
    calls = []
    output = tmp_path / "unused-output"
    with pytest.raises(api.WorkflowSettingRefusal) as failure:
        api.run(
            source,
            api.Plan.for_source(source),
            output,
            profile=api.Profile.PRODUCTION,
            pdf_target=api.PdfTarget.UA2,
            native_tools=_recorded_probe(calls),
        )
    assert failure.value.as_record().code == "native-pdf-target-requires-qualified-stack"
    assert calls == []
    assert not output.exists()
