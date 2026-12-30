# SPDX-License-Identifier: AGPL-3.0-only
"""Native integration cases for cli."""

import json
from importlib.resources import files
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from lxml import html

from odfa11y.cli import main
from tests.cli.test_cli import config
from tests.fixtures.schema import cli_payload
from tests.fixtures.writer import make_minimal_odt


def test_export_compare_and_run_with_real_libreoffice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], external_tool: Callable[..., str]
) -> None:
    soffice = external_tool("soffice", "libreoffice")
    source = make_minimal_odt(tmp_path / "a.odt")
    pdf = tmp_path / "a.pdf"
    assert main(["export", str(source), str(pdf), "--soffice", soffice]) == 0
    assert pdf.is_file()
    capsys.readouterr()
    assert main(["--json", "compare", str(source), str(source), "--soffice", soffice]) == 0
    comparison = cli_payload(capsys.readouterr().out)
    fidelity = next(
        row for row in comparison["report"]["facts"] if row["producer"] == "pdf-fidelity"
    )
    assert fidelity["raster_max_changed_ratio"] == 0.0
    assert main(["audit", str(pdf)]) == 0
    capsys.readouterr()
    arguments = ["run", str(source), "--plan", str(config(tmp_path)), "--soffice", soffice]
    assert main([*arguments, "--output-dir", str(tmp_path / "ev")]) == 0
    assert main(["evidence", "verify", str(tmp_path / "ev")]) == 0


def test_real_review_uses_each_distinct_warning_occurrence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], external_tool: Callable[..., str]
) -> None:
    source = tmp_path / "two-links.fodt"
    original = files("odfa11y").joinpath("examples/first-run.fodt").read_text(encoding="utf-8")
    links = (
        "<text:p>Email help@example.test for instructions.</text:p>"
        "<text:p>Email map@example.test for a map.</text:p>"
    )
    source.write_text(
        original.replace("</office:text>", links + "</office:text>"), encoding="utf-8"
    )
    plan = tmp_path / "plan.toml"
    assert main(["plan", "create", str(source), "--output", str(plan)]) == 0
    template = plan.read_text(encoding="utf-8")
    plan.write_text(
        template.replace("unanswered = true", 'title = "Garden orientation"', 1), encoding="utf-8"
    )
    bundle = tmp_path / "production"
    assert (
        main([
            "run",
            str(source),
            "--plan",
            str(plan),
            "--output-dir",
            str(bundle),
            "--profile",
            "production",
            "--soffice",
            external_tool("soffice", "libreoffice"),
            "--verapdf",
            external_tool("verapdf"),
        ])
        == 0
    )
    draft = tmp_path / "draft.json"
    assert main(["evidence", "prepare-review", str(bundle), "--output", str(draft)]) == 0
    draft_bytes = draft.read_bytes()
    draft_data = json.loads(draft_bytes)
    warnings = {"audit-remediated.1.LINK001", "audit-remediated.2.LINK001"}
    assert set(draft_data["exceptions"]) == warnings
    assert all(
        sum(
            line.lstrip().startswith(b'"' + identifier.encode() + b'":')
            for line in draft_bytes.splitlines()
        )
        == 1
        for identifier in warnings
    )
    capsys.readouterr()
    assert main(["--json", "evidence", "verify", str(bundle)]) == 0
    verified = cli_payload(capsys.readouterr().out)
    assert verified["disposition"] == "incomplete"
    assert set(verified["required_advisories"]) == warnings
    assert set(draft_data["answers"]) == set(verified["questions"])
    page = html.fromstring((bundle / "REVIEW.html").read_bytes())
    all_ids = page.xpath("//@id")
    assert len(set(all_ids)) == len(all_ids)
    checklist = page.get_element_by_id("checklist")
    assert all(identifier in checklist.text_content() for identifier in warnings)
    assert all(
        identifier not in details.text_content()
        for details in checklist.xpath(".//details")
        for identifier in warnings
    )
