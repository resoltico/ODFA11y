# SPDX-License-Identifier: AGPL-3.0-only
"""Text reports prioritize actionable facts without changing machine payloads."""

import json

from wcwidth import wcswidth

from odfa11y.cli import main
from odfa11y.cli.text import display_text, render_reports, terminal_text
from odfa11y.concepts.metadata import DocumentMetadata
from odfa11y.report import Location, Report, render_json
from odfa11y.report.model import ReportKind
from odfa11y.rules import registry as rules
from tests.fixtures.writer import make_minimal_odt
from tests.report.test_report import _report


def test_terminal_fields_escape_controls_and_preserve_unicode() -> None:
    assert terminal_text("a\x1b[2J\r\n\t\x85\u202e\u2028b") == (
        "a\\x1b[2J\\x0d\\x0a\\x09\\x85\\u202e\\u2028b"
    )
    assert terminal_text("Rīga 👩\u200d💻") == "Rīga 👩\u200d💻"


def test_text_report_prioritizes_findings_and_wraps_long_tokens() -> None:
    report = Report[object](
        kind=ReportKind.ODF,
        subject="sample.odt",
        facts=(DocumentMetadata(title="Metadata"),),
    )
    token = "https://example.test/" + "a" * 90
    report.raise_(
        rules.LINK001,
        "A long explanation " * 12,
        location=Location("content/paragraph[1]"),
        details={"text": token},
    )
    text = display_text(render_reports([report]), 80)
    assert "Findings: 0 error(s)" in text
    assert text.index(f"WARNING {rules.LINK001.id}") < text.index("Facts:")
    assert "location: content/paragraph[1]" in text
    assert token in "".join(line.strip() for line in text.splitlines())
    assert all(wcswidth(line) <= 80 for line in text.splitlines())


def test_controls_are_escaped_in_all_text_fields_and_retained_in_json() -> None:
    report = Report[object](
        kind=ReportKind.ODF, subject="doc\n.odt", facts=(DocumentMetadata(title="v\x85"),)
    )
    report.raise_(
        rules.LINK001,
        "m\x1b",
        location=Location.named("content", "paragraph", "p\u202e"),
        details={"text": "v\r"},
    )
    text = render_reports([report])
    assert all(character not in text for character in ("\x1b", "\r", "\x85", "\u202e", "\t"))
    assert "\\x0a" in text
    assert "Findings: 0 error(s)" in text
    payload = json.loads(render_json(report))
    assert payload["subject"] == "doc\n.odt"
    assert payload["findings"][0]["message"] == "m\x1b"


def test_text_report_shows_result_metadata_finding_and_decisions() -> None:
    lines = render_reports([_report()]).splitlines()
    assert lines[:2] == [
        "Subject: sample.odt (odf)",
        "Findings: 0 error(s), 1 warning(s), 0 info",
    ]
    assert "  odf-metadata.title: T" in lines
    assert "  pdf-fidelity.raster_changed_ratios: 2 record(s)" in lines
    assert f"  WARNING {rules.LINK001.id}: Needs review" in lines
    assert "    location: content/paragraph[2]" in lines
    assert any("text.linkify_addresses" in line for line in lines)
    assert any(line.strip() == "text: Two addresses" for line in lines)


def test_complete_response_wraps_stdout_and_stderr_without_changing_machine_paths(
    tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    name = "車" * 60 + ".odt"
    missing = "缺" * 60 + ".odt"
    make_minimal_odt(tmp_path / name, title="")
    assert main(["audit", name, missing, "--width", "30"]) == 3
    output = capsys.readouterr()
    assert "audits could not complete" in output.out.replace("\n", " ")
    assert "Next: Create a source-bound" in " ".join(output.out.split())
    assert "FileNotFoundError" in output.err
    assert name in "".join(output.out.splitlines())
    assert missing in "".join(output.err.splitlines())
    assert all(wcswidth(line) <= 30 for line in (output.out + output.err).splitlines())

    assert main(["--json", "audit", name, missing]) == 3
    payload = json.loads(capsys.readouterr().out)["payload"]
    assert [item["source_name"] for item in payload["inputs"]] == [name, missing]


def test_compare_and_doctor_report_their_own_scope(tmp_path, capsys, native_tools) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    assert main(["compare", str(source), str(source)], native_tools=native_tools) == 0
    compared = capsys.readouterr().out
    assert compared.startswith("Fidelity comparison accepted (exit 0).")
    assert "Gate:" not in compared

    assert main(["doctor"], native_tools=native_tools) == 0
    probed = capsys.readouterr().out
    assert "Environment probe exit 0." in probed
    assert "Gate:" not in probed
