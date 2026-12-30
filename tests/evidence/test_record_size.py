# SPDX-License-Identifier: AGPL-3.0-only
"""Published and accepted run records share one inclusive UTF-8 byte limit."""

from importlib import import_module
from pathlib import Path

import pytest

from odfa11y.api import Plan, Profile, run, verify_evidence
from odfa11y.evidence.bundle import EvidenceSizeExceeded
from odfa11y.run import record
from tests.fixtures.writer import make_minimal_odt


@pytest.mark.parametrize("spare_bytes", [1, 0, -1])
def test_run_record_limit_at_application_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spare_bytes: int
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt", title="Équipe orientation")
    plan = Plan.for_source(source)
    baseline = tmp_path / "baseline"
    run(source, plan, baseline, profile=Profile.SOURCE)
    encoded = (baseline / "run.json").read_bytes()
    assert len(encoded) > len(encoded.decode("utf-8"))
    limit = len(encoded) + spare_bytes
    monkeypatch.setattr(record, "MAX_RUN_BYTES", limit)

    parent = tmp_path / "attempt"
    parent.mkdir()
    bundle = parent / "bundle"
    if spare_bytes < 0:

        def unexpected_review(*args: object, **kwargs: object) -> None:
            pytest.fail("The review sheet was rendered for an oversized run record.")

        monkeypatch.setattr(
            import_module("odfa11y.application.run"), "render_review", unexpected_review
        )
        with pytest.raises(EvidenceSizeExceeded, match=f"run.json.*{limit}-byte"):
            run(source, plan, bundle, profile=Profile.SOURCE)
        assert list(parent.iterdir()) == []
    else:
        run(source, plan, bundle, profile=Profile.SOURCE)
        assert (bundle / "run.json").read_bytes() == encoded
        verified = verify_evidence(bundle)
        assert verified.integrity == verified.run_format == verified.completeness == "passed"
