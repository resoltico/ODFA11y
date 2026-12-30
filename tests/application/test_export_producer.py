# SPDX-License-Identifier: AGPL-3.0-only
"""The native producer refuses a staged output that is unreadable as PDF."""

from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter

from odfa11y import api
from odfa11y.errors import ToolFailure
from odfa11y.native import libreoffice
from odfa11y.native.process import ToolRun
from odfa11y.progress import Stage, Step, StepState
from tests.fixtures.native import native_fakes
from tests.fixtures.pdf import tagged_writer
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("missing", "expected regular PDF"),
        ("empty", "unreadable PDF"),
        ("non-pdf", "unreadable PDF"),
        ("truncated", "unreadable PDF"),
        ("no-pages", "contains no pages"),
    ],
)
def test_failed_pdf_output_preserves_explicit_replacement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    expected: str,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    destination = tmp_path / "existing.pdf"
    tagged_writer(["H1"]).write(destination)
    original = destination.read_bytes()
    stream = BytesIO()
    tagged_writer(["P"]).write(stream)
    outputs = {
        "empty": b"",
        "non-pdf": b"not a PDF",
        "truncated": stream.getvalue()[:-24],
        "no-pages": _page_less_pdf(),
    }
    _simulate_export(monkeypatch, outputs.get(kind))
    with pytest.raises(ToolFailure, match=expected):
        api.export(source, destination, replace=True, native_tools=_operations())
    assert destination.read_bytes() == original


@pytest.mark.parametrize("page_less", [False, True])
def test_run_and_compare_attribute_bad_output_to_the_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    page_less: bool,
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    _simulate_export(monkeypatch, _page_less_pdf() if page_less else b"")
    bundle = tmp_path / "run"
    result = api.run(source, api.Plan.for_source(source), bundle, native_tools=_operations())
    assert result.outcome_kind == "execution-failure"
    assert result.failed_stage == Stage.EXPORT_SOURCE
    assert not (bundle / "source.pdf").exists()
    assert not (bundle / "remediated.pdf").exists()
    events = []
    compared = api.compare(source, source, native_tools=_operations(), observer=events.append)
    assert compared.failure is not None
    assert ("contains no pages" if page_less else "unreadable PDF") in compared.failure.message
    assert compared.report is None
    assert (events[-1].step, events[-1].state) == (Step.EXPORT_SOURCE, StepState.FAILED)
    assert all(event.step != Step.COMPARE_FIDELITY for event in events)


def test_page_less_input_keeps_the_pdf_diagnostic(tmp_path: Path) -> None:
    document = tmp_path / "empty-pages.pdf"
    document.write_bytes(_page_less_pdf())
    result = api.audit(document)
    assert result.outcome_kind == "errors"
    assert any(item.rule_id == "PDF010" for report in result.reports for item in report.findings)


def _page_less_pdf() -> bytes:
    stream = BytesIO()
    PdfWriter().write(stream)
    return stream.getvalue()


def _operations() -> api.NativeTools:
    return replace(native_fakes(), export=libreoffice.export_pdfua)


def _simulate_export(monkeypatch: pytest.MonkeyPatch, payload: bytes | None) -> None:
    def convert(command: list[str], **_options: object) -> ToolRun:
        output = Path(command[command.index("--outdir") + 1])
        if payload is not None:
            (output / (Path(command[-1]).stem + ".pdf")).write_bytes(payload)
        return ToolRun(0, b"", "", False, False)

    monkeypatch.setattr(libreoffice, "run_bounded", convert)
