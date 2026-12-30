# SPDX-License-Identifier: AGPL-3.0-only
"""Manifest item overrides follow the same applicability as explicit run options."""

import json
from pathlib import Path

import pytest

from odfa11y import api
from tests.batch.test_batch import write_batch_file
from tests.fixtures.native import native_fakes, refusing
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize("profile", [api.Profile.SOURCE, api.Profile.PDF])
def test_manifest_timeout_is_explicit_and_other_items_stay_independent(
    tmp_path: Path, profile: api.Profile
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = tmp_path / "plan.toml"
    plan.write_text(plan_header(source), encoding="utf-8")
    config = tmp_path / "workflow.toml"
    config.write_text("[workflow]\ntimeout = 5\n", encoding="utf-8")
    settings = api.workflow_settings(config=config, overrides={"profile": profile})
    assert settings.origins["timeout"] == "config"
    manifest = write_batch_file(
        tmp_path, [("override", source.name, plan.name), ("inherited", source.name, plan.name)]
    )
    original = manifest.read_text(encoding="utf-8")
    manifest.write_text(
        original.replace('id = "override"', 'id = "override"\noptions = {timeout = 0.125}').replace(
            'id = "inherited"', 'id = "inherited"\noptions = {warning_policy = "strict"}'
        ),
        encoding="utf-8",
    )
    output = tmp_path / "batch"
    calls = []
    native = (
        api.NativeTools(locate=refusing(calls), validator=refusing(calls))
        if profile is api.Profile.SOURCE
        else native_fakes()
    )
    batch = api.batch(manifest, output, settings=settings, native_tools=native)
    overridden, inherited = batch.items
    baseline = json.loads((output / "inherited/run.json").read_bytes())
    assert baseline["warning_policy"] == "strict"
    assert inherited.error is None
    if profile is api.Profile.SOURCE:
        assert baseline["tool_timeout"] == 120
        assert calls == []
        assert not settings.applicability["timeout"].active
        with pytest.raises(api.WorkflowSettingRefusal) as direct:
            api.run(
                source, plan, tmp_path / "direct", profile=profile, tools=api.Tools(timeout=0.125)
            )
        assert not (output / "override").exists()
        assert overridden.error is not None
        assert overridden.error.code == direct.value.as_record().code == "inactive-for-profile"
        assert overridden.error.message == direct.value.as_record().message
        assert overridden.outcome_kind is api.OutcomeKind.USAGE_ERROR
    else:
        assert settings.applicability["timeout"].active
        assert baseline["tool_timeout"] == 5
        assert overridden.error is None
        changed = json.loads((output / "override/run.json").read_bytes())
        assert changed["tool_timeout"] == 0.125
    terminal = output / ".journal/override.terminal.json"
    original_terminal = terminal.read_bytes()
    resumed = api.batch(manifest, output, settings=settings, native_tools=native, resume=True)
    assert resumed.as_dict() == batch.as_dict()
    assert terminal.read_bytes() == original_terminal
