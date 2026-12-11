# SPDX-License-Identifier: AGPL-3.0-only
"""Compressed consumption bounds apply independently of accessibility tagging."""

from dataclasses import replace
lazy from pathlib import Path

import pytest
from pypdf.errors import PyPdfError
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject

from odfa11y.errors import ToolFailure
from odfa11y.pdf import audit_pdfua
from odfa11y.pdf.fidelity.snapshot import read_snapshot
from odfa11y.pdf.reading import default_limits, limits, open_pdf
from odfa11y.rules import registry as rules
from tests.fixtures.pdf import register, tagged_writer


@pytest.mark.parametrize("tagged", [False, True])
@pytest.mark.parametrize("limit", [99, 100, 101])
def test_real_compressed_content_boundary(tmp_path: Path, limit: int, *, tagged: bool) -> None:
    writer = tagged_writer(["H1"])
    del writer.root_object["/Metadata"]
    if not tagged:
        del writer.root_object["/StructTreeRoot"]
    stream = DecodedStreamObject()
    stream.set_data(b" " * 100)
    writer.pages[0][NameObject("/Contents")] = register(writer, stream.flate_encode())
    path = tmp_path / "compressed.pdf"
    writer.write(path)
    if limit < 100:
        with pytest.raises((ToolFailure, PyPdfError), match=r"(limit|Limit|bytes)"):
            _read_with_limit(path, limit)
    else:
        _read_with_limit(path, limit)


def test_aggregate_and_auxiliary_streams(tmp_path: Path) -> None:
    writer = tagged_writer(["H1"])
    references = []
    for _ in range(3):
        stream = DecodedStreamObject()
        stream.set_data(b" " * 40)
        references.append(register(writer, stream.flate_encode()))
    writer.pages[0][NameObject("/Contents")] = ArrayObject(references[:2])
    writer.root_object[NameObject("/Metadata")] = references[2]
    path = tmp_path / "aggregate.pdf"
    writer.write(path)
    with pytest.raises((ToolFailure, PyPdfError), match=r"(limit|Limit|bytes)"):
        _read_with_limit(path, 119)
    _read_with_limit(path, 120)


@pytest.mark.parametrize("tagged", [False, True])
def test_endpoints_refuse_resource_overflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, tagged: bool
) -> None:
    writer = tagged_writer(["H1"])
    if not tagged:
        del writer.root_object["/StructTreeRoot"]
    path = tmp_path / "limited.pdf"
    writer.write(path)
    monkeypatch.setattr(limits, "MAX_CONTENT_BYTES", 10)
    assert rules.PDF001.id in {f.rule_id for f in audit_pdfua(path).findings}
    with pytest.raises((ToolFailure, PyPdfError)):
        read_snapshot(path)


def test_extraction_depth_is_a_controlled_failure(tmp_path: Path) -> None:
    writer = tagged_writer(["H1"])
    stream = DecodedStreamObject()
    # A text-showing operator makes extraction inspect the nested operand.
    stream.set_data(b"[" * 2_000 + b"]" * 2_000 + b" TJ")
    writer.pages[0][NameObject("/Contents")] = register(writer, stream)
    path = tmp_path / "deep.pdf"
    writer.write(path)
    assert rules.PDF001.id in {f.rule_id for f in audit_pdfua(path).findings}
    with pytest.raises(ToolFailure, match="Cannot extract bounded PDF text"):
        read_snapshot(path)


def test_embedded_type1_fallback_font_counts_toward_budget(tmp_path: Path) -> None:
    writer = tagged_writer(["H1"])
    del writer.root_object["/Metadata"]
    stream = DecodedStreamObject()
    stream.set_data(b" " * 100)
    font = DictionaryObject({
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/FontDescriptor"): DictionaryObject({
            NameObject("/FontFile"): register(writer, stream.flate_encode())
        }),
    })
    resources = writer.pages[0].get("/Resources")
    assert isinstance(resources, DictionaryObject)
    resources[NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
    path = tmp_path / "type1.pdf"
    writer.write(path)
    with pytest.raises((ToolFailure, PyPdfError)):
        _read_with_limit(path, 99)
    _read_with_limit(path, 200)


def _read_with_limit(path: Path, limit: int) -> None:
    selected = replace(default_limits(), decoded_bytes=limit, invocation_bytes=limit)
    with open_pdf(path, selected):
        pass
