# SPDX-License-Identifier: AGPL-3.0-only
"""Verify ownership of native Relax NG verdicts and diagnostic entries."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from lxml import etree

from odfa11y.errors import ToolFailure
from odfa11y.odf import relaxng
from odfa11y.odf.relaxng import CompiledRelaxNG, RelaxNGDiagnostic


def test_validator_owns_the_log_until_its_diagnostics_are_detached(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "grammar.rng"
    path.write_text("<fixture/>")
    entry = SimpleNamespace(message="first", path="/first", type=42)
    owners: list[CompiledRelaxNG] = []

    class Native:
        def __init__(self, _grammar):
            self.index = len(owners)

        def validate(self, _content):
            assert owners[self.index]._lock.locked()
            return False

        @property
        def error_log(self):
            assert owners[self.index]._lock.locked()
            return [entry]

    monkeypatch.setattr(relaxng.etree, "RelaxNG", Native)
    owners.append(CompiledRelaxNG(path))
    owners.append(CompiledRelaxNG(path))
    assert owners[0]._lock is not owners[1]._lock
    old = owners[0].check(etree.Element("first"))
    entry.message = "second"
    entry.path = "/second"
    with owners[0]._lock:
        assert owners[1].check(etree.Element("second")) == (
            RelaxNGDiagnostic("second", "/second", 42),
        )
    assert old == (RelaxNGDiagnostic("first", "/first", 42),)


@pytest.mark.parametrize("crash", [False, True])
def test_native_failure_without_a_verdict_or_diagnostics_cannot_pass(
    tmp_path: Path, monkeypatch, crash: bool
) -> None:
    path = tmp_path / "grammar.rng"
    path.write_text("<fixture/>")

    def validate(_content):
        if crash:
            message = "native failure"
            raise etree.RelaxNGValidateError(message)
        return False

    monkeypatch.setattr(
        relaxng.etree, "RelaxNG", lambda _grammar: SimpleNamespace(validate=validate, error_log=())
    )
    expected = "could not complete" if crash else "failure without diagnostics"
    with pytest.raises(ToolFailure, match=expected):
        CompiledRelaxNG(path).check(etree.Element("fixture"))
