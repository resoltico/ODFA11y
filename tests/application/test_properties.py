# SPDX-License-Identifier: AGPL-3.0-only
"""State invariants that must hold for every input, not just hand-picked examples."""

import contextlib
import json
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

from hypothesis import event, example, given, note
from hypothesis import strategies as st
from lxml import etree

from odfa11y.concepts.preservation import ProtectedPackage
from odfa11y.decisions.edit import Status
from odfa11y.errors import PackageError, PlanError
from odfa11y.families.text import linkify_plain_addresses, split_trailing_punctuation
from odfa11y.odf import NS, OdfDocument, PackageStorage, Part, qn, validate
from odfa11y.odf.allowance import Allowance, Removed
from odfa11y.remediate.catalogue import load_plan
from odfa11y.report import RULES, Report
from odfa11y.report.model import ReportKind
from tests.fixtures.answers import (
    Authored,
    address_input,
    graphic_answer,
    graphic_inputs,
    header_answer,
    header_inputs,
    metadata_input,
    spacer_input,
)
from tests.fixtures.operations import apply_answers
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import TEXT_MEDIA_TYPE, make_minimal_odt
lazy from tests.fixtures.writer import Features

ADDRESSES = st.sampled_from([
    ("https://example.test/a_(b)", "https://example.test/a_(b)"),
    ("http://example.test/path?q=1", "http://example.test/path?q=1"),
    ("qa@example.test", "mailto:qa@example.test"),
    ("first.last+tag@sub.example.test", "mailto:first.last+tag@sub.example.test"),
])
# Keep the generated payload separate from reserved ODF members. Each component
# starts with a letter, excluding both directory traversal and empty segments.
SEGMENT = st.text(alphabet="abcdef0123456789._-", max_size=8).map(lambda rest: "a" + rest)
MEMBER_NAMES = st.lists(SEGMENT, min_size=1, max_size=3).map(
    lambda parts: "Extras/" + "/".join(parts)
)
MEMBERS = st.dictionaries(MEMBER_NAMES, st.binary(max_size=64), max_size=6)


def _paragraph_tree(text: str) -> etree._ElementTree:
    root = etree.Element(qn("office", "document-content"))
    body = etree.SubElement(root, qn("office", "body"))
    flow = etree.SubElement(body, qn("office", "text"))
    etree.SubElement(flow, qn("text", "p")).text = text
    return etree.ElementTree(root)


def _member_bytes(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names))
        return {name: archive.read(name) for name in names}


@given(st.text(alphabet="abc.,;:()[]{}/", max_size=16))
def test_trailing_punctuation_split_is_lossless_and_stable(raw: str) -> None:
    token, suffix = split_trailing_punctuation(raw)
    assert token + suffix == raw
    assert set(suffix) <= set(".,;:)]}")
    assert not token.endswith(tuple(".,;:"))
    assert split_trailing_punctuation(token) == (token, "")


@given(
    st.text(alphabet="abc XYZ", max_size=12),
    st.lists(ADDRESSES, max_size=8),
    st.sampled_from([" ", ", ", ". "]),
)
@example("Contact", [("qa@example.test", "mailto:qa@example.test")], ". ")
def test_linkification_preserves_visible_text_and_is_idempotent(
    prose: str, expected: list[tuple[str, str]], separator: str
) -> None:
    text = prose + " " + separator.join(label for label, _ in expected)
    tree = _paragraph_tree(text)
    inserted = linkify_plain_addresses(tree)
    event("linkification", payload="inserted links" if inserted else "no links")
    assert "".join(tree.getroot().itertext()) == text
    links = tree.getroot().findall(f".//{qn('text', 'a')}")
    assert inserted == len(expected)
    assert [(link.text, link.get(qn("xlink", "href"))) for link in links] == expected
    assert linkify_plain_addresses(tree) == 0


@given(st.lists(st.text(alphabet="ab ", max_size=4), max_size=8), st.data())
def test_masked_proof_requires_every_removed_empty_block(
    after: list[str], data: st.DataObject
) -> None:
    with tempfile.TemporaryDirectory() as directory:
        source = make_minimal_odt(Path(directory) / "source.odt")
        document = OdfDocument.open(source)
        body = document.tree(Part.CONTENT).find("office:body/office:text", namespaces=NS)
        assert body is not None
        for child in list(body):
            body.remove(child)
        for text in after:
            etree.SubElement(body, qn("text", "p")).text = text
        removed = []
        for _ in range(data.draw(st.integers(min_value=1, max_value=4))):
            node = etree.Element(qn("text", "p"))
            body.insert(data.draw(st.integers(min_value=0, max_value=len(body))), node)
            removed.append(node)
        before = ProtectedPackage.capture(document)
        for node in removed:
            body.remove(node)
        candidate = ProtectedPackage.capture(document)
        permissions = tuple(Removed(Part.CONTENT, node) for node in removed)
        assert before.preserved(candidate, Allowance(permissions))
        assert not before.preserved(candidate, Allowance(permissions[:-1]))


@given(MEMBERS)
def test_saved_package_round_trips_members_and_keeps_mimetype_first(
    members: dict[str, bytes],
) -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = make_minimal_odt(root / "source.odt")
        original = _member_bytes(source)
        package = PackageStorage(source)
        for name, data in members.items():
            package.write_member(name, data)
        saved = package.save(root / "saved.odt")
        reloaded = PackageStorage(saved)
        expected = original | members
        assert _member_bytes(saved) == expected
        assert {name: reloaded.read(name) for name in expected} == expected
        event("package round trip", payload="with added members" if members else "unchanged")
        with zipfile.ZipFile(saved) as archive:
            first = archive.infolist()[0]
            assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
            assert archive.read("mimetype").decode("ascii") == TEXT_MEDIA_TYPE


@given(st.none() | st.binary(max_size=256))
@example(payload=None)
def test_arbitrary_bytes_are_loaded_or_rejected_with_a_package_error(
    payload: bytes | None,
) -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "input.odt"
        if payload is None:
            make_minimal_odt(path)
            assert PackageStorage(path).read("mimetype").decode("ascii") == TEXT_MEDIA_TYPE
            event("package load", payload="known valid")
            return
        path.write_bytes(payload)
        with contextlib.suppress(PackageError):
            PackageStorage(path)


@given(st.integers(min_value=0, max_value=4000), st.integers(min_value=0, max_value=255))
@example(offset=118, value=0)  # invalid deflate block length once escaped as zlib.error
@example(offset=1656, value=6)  # bogus member location once escaped as OSError on Windows
def test_corrupted_package_bytes_are_loaded_or_rejected_with_a_package_error(
    offset: int, value: int
) -> None:
    with tempfile.TemporaryDirectory() as directory:
        source = make_minimal_odt(Path(directory) / "source.odt")
        data = bytearray(source.read_bytes())
        data[offset % len(data)] = value
        source.write_bytes(bytes(data))
        with contextlib.suppress(PackageError):
            PackageStorage(source)


@given(st.none() | st.binary(max_size=128))
@example(payload=None)
def test_arbitrary_configuration_bytes_are_accepted_or_rejected_with_a_config_error(
    payload: bytes | None,
) -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.toml"
        if payload is None:
            source = make_minimal_odt(Path(directory) / "source.odt")
            path.write_text(plan_header(source), encoding="utf-8")
            assert load_plan(path).header.schema_version == 2
            event("plan load", payload="known valid")
            return
        path.write_bytes(payload)
        with contextlib.suppress(PlanError):
            load_plan(path)


@given(st.lists(st.sampled_from(sorted(RULES)), max_size=10))
def test_report_counts_partition_findings(rule_ids: list[str]) -> None:
    report = Report(kind=ReportKind.ODF, subject="synthetic")
    expected = Counter(RULES[rule_id].severity.value for rule_id in rule_ids)
    for rule_id in rule_ids:
        report.raise_(RULES[rule_id])
    assert (report.error_count, report.warning_count, report.info_count) == (
        expected["error"],
        expected["warning"],
        expected["info"],
    )
    assert json.loads(json.dumps(report.as_dict()))["summary"] == {
        "errors": expected["error"],
        "warnings": expected["warning"],
        "info": expected["info"],
    }


FEATURE_FLAGS = st.fixed_dictionaries({
    "with_plain_email": st.booleans(),
    "with_data_table": st.booleans(),
    "with_image_without_alt": st.booleans(),
    "add_blank_body_paragraph": st.booleans(),
})
EDIT_NAMES = ("title", "language", "alt", "headers", "linkify", "spacers")
CHOICES = st.sets(st.sampled_from(EDIT_NAMES), min_size=1)


def _writer_values(document: OdfDocument) -> dict[str, object]:
    content = document.tree(Part.CONTENT)
    meta = document.tree(Part.META)
    styles = document.tree(Part.STYLES)
    props = styles.find(".//style:default-style/style:text-properties", namespaces=NS)
    assert props is not None
    paragraphs = content.findall(".//office:text/text:p", namespaces=NS)
    return {
        "title": meta.findtext(".//dc:title", namespaces=NS),
        "language": (
            meta.findtext(".//dc:language", namespaces=NS),
            props.get(qn("fo", "language")),
            props.get(qn("fo", "country")),
        ),
        "alt": content.findtext(".//draw:frame/svg:desc", namespaces=NS),
        "headers": len(
            content.findall(".//table:table-header-rows/table:table-row", namespaces=NS)
        ),
        "linkify": tuple(
            (node.text, node.get(qn("xlink", "href")))
            for node in content.findall(".//text:a", namespaces=NS)
        ),
        "spacers": sum(not p.text and not len(p) for p in paragraphs),
        "heading": content.findtext(".//text:h", namespaces=NS),
        "paragraphs": tuple(
            text
            for p in paragraphs
            if p.find("draw:frame", namespaces=NS) is None
            and (text := "".join(p.itertext()).strip())
        ),
        "cells": tuple(
            "".join(cell.itertext()).strip()
            for cell in content.findall(".//table:table-cell", namespaces=NS)
        ),
    }


@given(FEATURE_FLAGS, CHOICES)
@example(features={}, choices=set(EDIT_NAMES))
def test_any_applicable_operation_subset_keeps_the_schema_valid_and_is_idempotent(
    features: Features, choices: set[str]
) -> None:
    features = features.copy()
    features["with_image_without_alt"] = (
        features.get("with_image_without_alt", False) or "alt" in choices
    )
    features["with_data_table"] = features.get("with_data_table", False) or "headers" in choices
    features["with_plain_email"] = features.get("with_plain_email", False) or "linkify" in choices
    features["add_blank_body_paragraph"] = (
        features.get("add_blank_body_paragraph", False) or "spacers" in choices
    )
    operations: list[Authored] = []
    if choices & {"title", "language"}:
        operations.append(
            metadata_input(
                title="Generated title" if "title" in choices else None,
                language="de-AT" if "language" in choices else None,
            )
        )
    if "alt" in choices:
        operations.append(graphic_inputs({"Logo": graphic_answer("Logo", "Description")}))
    if "headers" in choices:
        operations.append(header_inputs({"Data": header_answer(1)}))
    if "linkify" in choices:
        operations.append(address_input())
    if "spacers" in choices:
        operations.append(spacer_input())
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = make_minimal_odt(root / "source.odt", features=features)
        original_bytes = source.read_bytes()
        original_members = _member_bytes(source)
        expected = _writer_values(OdfDocument.open(source))
        edited_values = {
            "title": "Generated title",
            "language": ("de-AT", "de", "AT"),
            "alt": "Description",
            "headers": 1,
            "linkify": (("test@example.com", "mailto:test@example.com"),),
            "spacers": 0,
        }
        expected.update({name: edited_values[name] for name in choices})
        first_path = root / "first.odt"
        note(f"Requested edits: {', '.join(sorted(choices))}")
        first = apply_answers(source, first_path, operations)
        assert first.destination == first_path
        assert len(first.outcomes) == len(choices)
        assert all(outcome.status is Status.APPLIED for outcome in first.outcomes)
        candidate = OdfDocument.open(first_path)
        assert validate(candidate).violations == {}
        assert _writer_values(candidate) == expected
        for name in sorted(choices):
            event("applied edit", payload=name)

        candidate_members = _member_bytes(first_path)
        permitted_members = {
            "title": {"meta.xml"},
            "language": {"meta.xml", "styles.xml"},
        }
        changed = set().union(*(permitted_members.get(name, {"content.xml"}) for name in choices))
        assert candidate_members.keys() == original_members.keys()
        assert all(
            candidate_members[name] == data
            for name, data in original_members.items()
            if name not in changed
        )
        assert source.read_bytes() == original_bytes

        second_path = root / "second.odt"
        second = apply_answers(first_path, second_path, operations)
        assert second.destination == second_path
        assert all(outcome.status is not Status.APPLIED for outcome in second.outcomes)
        assert _member_bytes(second_path) == candidate_members
