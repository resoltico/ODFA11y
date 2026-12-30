# SPDX-License-Identifier: AGPL-3.0-only
"""Core document comparison owns input refusal, private renders and source identity."""

import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from odfa11y import api
from odfa11y.application.compare import compare_documents, is_pdf
from odfa11y.application.export import export_document
from odfa11y.application.native import NativeTools
from odfa11y.application.tools import Tools
from odfa11y.errors import DocumentRefusal, PackageError, ToolFailure
from odfa11y.plans.fidelity import Pagination
from tests.fixtures.native import refusing
from tests.fixtures.native_resources import writer_resource
from tests.fixtures.pdf import text_pdf
from tests.fixtures.writer import make_minimal_odt
lazy from odfa11y.native.libreoffice import ExportSettings


def test_core_comparison_preflights_both_inputs_before_export(
    native_tools: NativeTools, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    calls: list[object] = []
    native_tools = replace(native_tools, export=refusing(calls))
    with pytest.raises(FileNotFoundError):
        compare_documents(
            source, tmp_path / "missing", Pagination.SAME(), native_tools=native_tools
        )
    assert not calls


def test_core_pdf_probe_refuses_fifo_without_opening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX FIFO")
    fifo = tmp_path / "input"
    os.mkfifo(fifo)
    calls: list[object] = []
    monkeypatch.setattr("os.open", lambda *args: calls.append(args))
    with pytest.raises(PackageError, match="regular file"):
        is_pdf(fifo)
    assert not calls


def test_core_pdf_comparison_keeps_original_report_identity(tmp_path: Path) -> None:
    source = text_pdf(tmp_path / "source.pdf", [["Example"]])
    candidate = text_pdf(tmp_path / "candidate.pdf", [["Example"]])
    before = (source.read_bytes(), candidate.read_bytes())
    events: list[tuple[str, str]] = []
    report = compare_documents(
        source,
        candidate,
        Pagination.SAME(),
        tools=Tools(),
        on_progress=lambda event: events.append((event.step, event.state)),
    )
    assert report.error_count == 0
    assert report.sources == (candidate, source)
    assert report.subject == "candidate.pdf vs source.pdf"
    assert events == [("compare-fidelity", "running"), ("compare-fidelity", "completed")]
    assert (source.read_bytes(), candidate.read_bytes()) == before


def test_core_odf_comparison_keeps_renders_alive_and_cleans_scratch(
    native_tools: NativeTools, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    candidate = make_minimal_odt(tmp_path / "candidate.odt")
    profiles: list[Path] = []
    rendered: list[Path] = []

    def render(path: Path, destination: Path, settings: ExportSettings) -> Path:
        assert path not in {source, candidate}
        assert path.name in {source.name, candidate.name}
        assert path.read_bytes() == (source if path.name == source.name else candidate).read_bytes()
        assert settings.profile_dir is not None
        profiles.append(Path(settings.profile_dir))
        rendered.append(destination)
        return text_pdf(destination, [["Example"]])

    native_tools = replace(native_tools, export=render)
    report = compare_documents(source, candidate, Pagination.SAME(), native_tools=native_tools)
    assert report.error_count == 0
    assert profiles[0] == profiles[1]
    assert all(not path.exists() for path in rendered)
    assert not profiles[0].parent.exists()
    assert report.sources == (candidate, source)
    assert str(profiles[0].parent) not in str(report.as_dict())


def test_guarded_core_export_refuses_unresolved_resources_before_native_boundary(
    native_tools: NativeTools, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = writer_resource(tmp_path, "https://example.test/image.png")
    before = source.read_bytes()
    calls: list[object] = []
    native_tools = replace(native_tools, export=refusing(calls))
    with pytest.raises(DocumentRefusal, match="resource"):
        export_document(
            source, tmp_path / "out.pdf", Tools(soffice="missing-tool"), native_tools=native_tools
        )
    assert not calls
    assert source.read_bytes() == before
    assert not (tmp_path / "out.pdf").exists()


def test_core_comparison_cleans_private_render_after_candidate_export_failure(
    native_tools: NativeTools, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    candidate = make_minimal_odt(tmp_path / "candidate.odt")
    before = (source.read_bytes(), candidate.read_bytes())
    rendered: list[Path] = []

    def render(path: Path, destination: Path, _settings: ExportSettings) -> Path:
        if destination.name == "candidate.pdf":
            msg = "Candidate native export failed"
            raise ToolFailure(msg)
        rendered.append(destination)
        return text_pdf(destination, [["Example"]])

    native_tools = replace(native_tools, export=render)
    with pytest.raises(ToolFailure, match="Candidate native export failed"):
        compare_documents(source, candidate, Pagination.SAME(), native_tools=native_tools)
    assert rendered
    assert not rendered[0].parent.exists()
    assert (source.read_bytes(), candidate.read_bytes()) == before


def test_comparison_preserves_published_differences_after_private_cleanup_fault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = ["A Writer layout control", "The same text", "An unchanged sequence"]
    source = text_pdf(tmp_path / "source.pdf", [lines], top=180)
    candidate = text_pdf(tmp_path / "candidate.pdf", [lines], top=140)
    target = tmp_path / "difference-images"
    real = tempfile.TemporaryDirectory

    @contextmanager
    def fail_cleanup(*args, **kwargs):
        with real(*args, **kwargs) as temporary:
            yield temporary
        if kwargs.get("prefix") == "odfa11y-differences-":
            message = "Controlled comparison cleanup failure."
            raise OSError(message)

    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "TemporaryDirectory", fail_cleanup)
        result = api.compare(source, candidate, diff_dir=target)

    assert result.report is not None
    assert {finding.rule_id for finding in result.report.findings} == {"FIDELITY005"}
    assert result.inspection_outcome == "errors"
    assert result.outcome_kind == "execution-failure"
    assert result.difference_output is not None
    assert result.difference_output.published
    assert result.secondary_failure is not None
    assert result.secondary_failure.code == "comparison-cleanup-failed"
    assert (target / "page-001-diff.png").read_bytes().startswith(b"\x89PNG")
