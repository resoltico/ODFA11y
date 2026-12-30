# SPDX-License-Identifier: AGPL-3.0-only
"""Independent controls for current settings, content and evidence contracts."""

import hashlib
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from lxml import etree

from odfa11y import api
from odfa11y.budget import Budget, BudgetExceeded
from odfa11y.cli import main
from odfa11y.contrast import measure
from odfa11y.language_tags import registry_status
from odfa11y.safe_xml import parse_secure
from tests.fixtures.native import native_fakes
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("en-GB", "registered"),
        ("zzzzzz", "unknown"),
        ("x-sample", "private-use"),
        ("iw-IL", "deprecated"),
        ("i-klingon", "deprecated"),
        ("en-u-ca-gregory", "extension"),
    ],
)
def test_registry_membership_is_not_just_syntax(tag: str, expected: str) -> None:
    assert registry_status(tag) == expected


def test_contrast_uses_unrounded_thresholds_and_actual_large_text_size() -> None:
    below = 1.055 * math.pow((1.05 / 4.499) - 0.05, 1 / 2.4) - 0.055
    black = (0.0, 0.0, 0.0)
    white = (1.0, 1.0, 1.0)
    assert measure("p", black, white, 12, bold=False).ratio == 21
    assert measure("p", (below, below, below), white, 13.99, bold=True).result == "below"
    assert measure("p", (below, below, below), white, 14, bold=True).result == "meets"
    assert measure("p", (below, below, below), white, 18, bold=False).result == "meets"


def test_workflow_precedence_tracks_origins(tmp_path: Path) -> None:
    config = tmp_path / "workflow.toml"
    config.write_text(
        '[workflow]\nprofile="production"\nwarning_policy="strict"\ntimeout=10\nsoffice="bin/office"'
    )
    environment = {"ODFA11Y_PROFILE": "pdf", "ODFA11Y_TIMEOUT": "12"}
    selected = api.workflow_settings(
        config=config, environment=environment, flags={"profile": "source"}
    )
    assert selected.profile == "source"
    assert selected.warning_policy == "strict"
    assert selected.timeout == 12
    assert selected.soffice == str(tmp_path / "bin/office")
    assert selected.origins["profile"] == "command-line"
    assert selected.origins["warning_policy"] == "config"
    assert selected.origins["timeout"] == "environment"
    assert selected.origins["pdf_target"] == "default"


def test_clock_and_evidence_limits_are_enforced_at_boundaries() -> None:
    ticks = [0.0]
    budget = Budget(2, 10, _clock=lambda: ticks[0])
    budget.retain(7)
    assert budget.call_timeout(8) == 2
    with pytest.raises(BudgetExceeded, match="byte"):
        budget.check_bytes(4)
    ticks[0] = 2.0
    with pytest.raises(BudgetExceeded, match="wall-time"):
        budget.check_time()


def test_evidence_budget_failure_does_not_publish_partial_bundle(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    output = tmp_path / "evidence"
    with pytest.raises(BudgetExceeded, match="byte"):
        api.run(
            source,
            api.Plan.for_source(source),
            output,
            profile=api.Profile.SOURCE,
            evidence_bytes=10,
        )
    assert not output.exists()


def test_external_report_cannot_grant_distribution_eligibility(tmp_path: Path) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    bundle = tmp_path / "evidence"
    private = tmp_path / "raw.xml"
    api.run(
        source,
        api.Plan.for_source(source),
        bundle,
        profile=api.Profile.PRODUCTION,
        native_tools=native_fakes(),
        private_validator_report=private,
    )
    assert private.read_bytes() != (bundle / "verapdf.xml").read_bytes()
    base = api.verify_evidence(bundle)
    pac = tmp_path / "pac.txt"
    pac.write_text("Synthetic external accessibility checker result. No conformance assertion.")
    declaration = tmp_path / "attachment.json"
    declaration.write_text(
        json.dumps({
            "schema_version": 1,
            "manifest_sha256": base.manifest_sha256,
            "artifact_sha256": base.artifact_sha256,
            "report_sha256": hashlib.sha256(pac.read_bytes()).hexdigest(),
            "tool": "Synthetic PAC report",
            "scope": "Machine observations for the candidate PDF",
            "privacy": "Invented document content",
        })
    )
    result = api.verify_evidence(bundle, external_validator=(declaration, pac))
    assert result.external_validator is not None
    assert result.disposition == "incomplete"
    pac.write_text("changed")
    assert (
        api.verify_evidence(bundle, external_validator=(declaration, pac)).outcome_kind == "errors"
    )


def test_xml_event_budget_rejects_dense_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("odfa11y.safe_xml.MAX_ELEMENTS", 5)
    assert parse_secure(b"<a><b/><b/><b/><b/></a>").tag == "a"
    with pytest.raises(etree.XMLSyntaxError, match="elements"):
        parse_secure(b"<a><b/><b/><b/><b/><b/></a>")


def test_named_report_never_overwrites_its_source(tmp_path: Path, capsys) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    expected = source.read_bytes()
    assert main(["audit", str(source), "--output", str(source), "--replace"]) == 4
    assert source.read_bytes() == expected
    assert not capsys.readouterr().out


@pytest.mark.parametrize("channel", ["config", "environment", "flags", "overrides"])
@pytest.mark.parametrize("value", [9_007_199_254_740_991, 9_007_199_254_740_992, 10**16])
def test_workflow_evidence_bytes_use_one_exact_exchange_range(
    tmp_path: Path, channel: str, value: int
) -> None:
    config = tmp_path / "workflow.toml"
    config.write_text(f"[workflow]\nevidence_bytes = {value}\n", encoding="utf-8")
    resolve = {
        "config": lambda: api.workflow_settings(config=config),
        "environment": lambda: api.workflow_settings(
            environment={"ODFA11Y_EVIDENCE_BYTES": str(value)}
        ),
        "flags": lambda: api.workflow_settings(flags={"evidence_bytes": str(value)}),
        "overrides": lambda: api.workflow_settings(overrides={"evidence_bytes": value}),
    }[channel]
    if value == 9_007_199_254_740_991:
        settings = resolve()
        assert settings.evidence_bytes == value
        assert settings.as_dict()["evidence_bytes"] == value
    else:
        with pytest.raises(api.InvalidOption, match="1 to 9007199254740991"):
            resolve()


def test_inherited_settings_remain_visible_and_explicit_inactive_requests_refuse(
    tmp_path: Path,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    plan = api.Plan.for_source(source)
    bundle = tmp_path / "evidence"
    config = tmp_path / "workflow.toml"
    config.write_text('[workflow]\npdf_target="ua2"\nverapdf="missing"\n', encoding="utf-8")
    settings = api.workflow_settings(
        config=config, environment={"ODFA11Y_TIMEOUT": "13"}, flags={"profile": "source"}
    )
    assert settings.pdf_target is api.PdfTarget.UA2
    assert settings.origins["pdf_target"] == "config"
    assert settings.origins["timeout"] == "environment"
    assert not settings.applicability["pdf_target"].active
    assert not settings.applicability["verapdf"].active
    assert not settings.applicability["timeout"].active
    for target, tools in (
        (api.PdfTarget.UA1, None),
        (None, api.Tools(timeout=120)),
        (None, api.Tools(soffice="absent")),
    ):
        with pytest.raises(api.InvalidOption, match="inactive for the source profile"):
            api.run(
                source, plan, bundle, profile=api.Profile.SOURCE, pdf_target=target, tools=tools
            )
        assert not bundle.exists()
    with pytest.raises(api.InvalidOption, match="verapdf is inactive"):
        api.batch(tmp_path / "missing-batch", bundle, tools=api.Tools(verapdf="missing"))
    assert not bundle.exists()
    result = api.run(source, plan, bundle, settings=settings)
    assert result.outcome_kind is api.OutcomeKind.PASSED
    assert result.toolchain.verapdf is None


def test_direct_settings_construction_cannot_bypass_execution_constraints() -> None:
    settings = api.workflow_settings()
    with pytest.raises(api.InvalidOption, match="origins must cover exactly"):
        replace(settings, origins={})
    with pytest.raises(api.InvalidOption, match="1 to 9007199254740991"):
        replace(settings, evidence_bytes=10**16)
    with pytest.raises(api.InvalidOption, match="supported workflow profile"):
        replace(settings, profile=cast("api.Profile", object()))
