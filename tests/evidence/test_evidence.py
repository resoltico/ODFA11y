# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence bundles: atomic publication, safe verification, path hygiene, honest review sheets."""

lazy from pathlib import Path

import pytest

from odfa11y.errors import IoFailure, OutputOccupied
from odfa11y.evidence import Redactor, require_free_directory
from odfa11y.families.text import SPEC
from tests.fixtures.bundles import write_run_bundle
from tests.fixtures.paths import REPOSITORY
from tests.fixtures.records import record

REVIEW_ITEMS = SPEC.review_items
NO_REDACTION = Redactor(())


def bundle(tmp_path: Path, artifacts: dict[str, bytes] | None = None) -> Path:
    """Write a bundle holding the given artifacts.

    Returns
    -------
    Path
        The published bundle directory.

    """
    sources = {}
    for name, data in (artifacts or {}).items():
        source = tmp_path / f"source-{len(sources)}.bin"
        source.write_bytes(data)
        sources[name] = source
    target = tmp_path / "bundle"
    write_run_bundle(target, record(), sources, NO_REDACTION)
    return target


def test_occupied_directories_are_refused_but_empty_ones_are_reused(tmp_path: Path) -> None:
    target = tmp_path / "bundle"
    target.mkdir()
    require_free_directory(target)
    write_run_bundle(target, record(), {}, NO_REDACTION)
    with pytest.raises(OutputOccupied):
        write_run_bundle(target, record(), {}, NO_REDACTION)
    file_path = tmp_path / "file"
    file_path.write_text("x")
    with pytest.raises(OutputOccupied):
        require_free_directory(file_path)


def test_failed_publication_leaves_no_partial_bundle(tmp_path: Path) -> None:
    target = tmp_path / "bundle"
    with pytest.raises(IoFailure):
        write_run_bundle(target, record(), {"x": tmp_path / "missing"}, NO_REDACTION)
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_review_items_appear_in_the_accessibility_guide() -> None:
    guide = (REPOSITORY / "docs/ACCESSIBILITY.md").read_text(encoding="utf-8").lower()
    for item in REVIEW_ITEMS:
        assert item.key in guide
