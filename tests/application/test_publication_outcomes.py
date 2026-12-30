# SPDX-License-Identifier: AGPL-3.0-only
"""Secondary file and directory errors cannot erase committed application results."""

import errno
from pathlib import Path

import pytest

import odfa11y as api
from odfa11y import publish
from odfa11y.errors import IoFailure
from odfa11y.evidence import check_bundle
from odfa11y.publish import PublicationSyncFailure
from tests.fixtures.native import native_fakes
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt


def test_run_distinguishes_staged_file_and_sealed_directory_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    plan = api.Plan.for_source(source)
    target = tmp_path / "bundle"

    def deny(path: Path) -> None:
        if path.name.startswith(".odfa11y-output-"):
            raise OSError(errno.EIO, "Staging I/O fault.")

    with monkeypatch.context() as patch:
        patch.setattr(publish, "_sync_directory", deny)
        with pytest.raises(IoFailure, match="finish staging"):
            api.run(source, plan, target, profile=api.Profile.SOURCE)
    assert not target.exists()

    def fail_after_commit(path: Path) -> None:
        if path == tmp_path and target.is_dir():
            raise OSError(errno.EIO, f"Publication I/O fault at {target}.")

    monkeypatch.setattr(publish, "_sync_directory", fail_after_commit)
    with pytest.raises(api.SealedRunSyncFailure) as error:
        api.run(source, plan, target, profile=api.Profile.SOURCE)
    assert error.value.outcome.output_phase == "evidence-sync"
    assert error.value.outcome.evidence_directory == str(target)
    assert str(target) not in error.value.outcome.failure.message
    assert error.value.outcome.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert check_bundle(target) == []
    assert source.read_bytes() == original


@pytest.mark.parametrize("operation", ["export", "remediate"])
def test_standalone_file_commit_retains_observed_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    original = source.read_bytes()
    target = tmp_path / ("result.pdf" if operation == "export" else "result.odt")

    def fail_after_commit(path: Path) -> None:
        if path == tmp_path and target.is_file():
            raise OSError(errno.EIO, "Publication I/O fault.")

    monkeypatch.setattr(publish, "_sync_directory", fail_after_commit)
    if operation == "export":
        result = api.export(source, target, native_tools=native_fakes())
        failure = result.failure
        assert result.output == target
        assert target.read_bytes().startswith(b"%PDF")
    else:
        plan = tmp_path / "plan.toml"
        plan.write_text(
            plan_header(source) + '[decisions."document.metadata"]\ntitle = "Invented"\n',
            encoding="utf-8",
        )
        result = api.remediate(source, target, plan)
        failure = result.output_failure
        assert result.destination == target
        assert result.published
        assert target.read_bytes() != original
    assert failure is not None
    assert failure.code == PublicationSyncFailure.code
    assert result.outcome_kind is api.OutcomeKind.EXECUTION_FAILURE
    assert source.read_bytes() == original


def test_private_sync_failure_redacts_the_detached_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = make_minimal_odt(tmp_path / "source.odt")
    target = tmp_path / "bundle"
    private = tmp_path / "private.xml"

    def fail_after_private_commit(parent: Path) -> None:
        if parent == tmp_path and private.is_file():
            raise OSError(errno.EIO, f"Private XML publication fault at {private}.")

    monkeypatch.setattr(publish, "_sync_directory", fail_after_private_commit)
    with pytest.raises(api.PrivateValidatorReportError) as stopped:
        api.run(
            source,
            api.Plan.for_source(source),
            target,
            profile=api.Profile.PRODUCTION,
            native_tools=native_fakes(),
            private_validator_report=private,
        )
    assert private.is_file()
    assert check_bundle(target) == []
    assert stopped.value.outcome.output_phase == "private-after-commit"
    assert str(private) not in stopped.value.outcome.failure.message
