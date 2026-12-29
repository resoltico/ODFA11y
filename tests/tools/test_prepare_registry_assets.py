# SPDX-License-Identifier: AGPL-3.0-only
"""Exercise the local registry handoff with a read-only GitHub CLI fixture."""

import hashlib
import json
import os
import subprocess
import sys
lazy from pathlib import Path

import pytest

from tests.fixtures.paths import REPOSITORY

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX registry launcher fixture")

WHEEL = "odfa11y-0.9.0-py3-none-any.whl"
ARCHIVE = "odfa11y-0.9.0.tar.gz"
RECEIPT = "SHA256SUMS"
FILES = {WHEEL: b"Invented wheel", ARCHIVE: b"Invented source"}
DRIVER = """
import json
import os
from pathlib import Path
import shutil
import sys

remote = Path(os.environ["REGISTRY_FIXTURE"])
operation, tag, *args = sys.argv[2:]
assert sys.argv[1] == "release"
assert tag == "v0.9.0" and args[args.index("--repo") + 1] == "synthetic/example"
with (remote / "calls.jsonl").open("a") as log:
    log.write(json.dumps([operation, *args]) + "\\n")
assert not (remote.parent / "dist").exists()
if operation == "view":
    print((remote / "metadata.json").read_text())
elif operation == "download":
    target = args[args.index("--pattern") + 1]
    if not (remote / target).is_file():
        raise SystemExit(5)
    shutil.copyfile(remote / target, Path(args[args.index("--dir") + 1]) / target)
elif operation == "verify-asset":
    path = Path(args[0])
    if path.name == os.environ.get("REJECT_ASSET"):
        raise SystemExit(6)
    assert path.read_bytes() == (remote / path.name).read_bytes()
    if path.name == os.environ.get("CREATE_DEST_ON_VERIFY"):
        (remote.parent / "dist").mkdir()
else:
    raise AssertionError(operation)
"""


def _receipt(files: dict[str, bytes]) -> bytes:
    return b"".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode() for name, data in files.items()
    )


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    remote = tmp_path / "remote"
    remote.mkdir()
    for name, data in {**FILES, RECEIPT: _receipt(FILES)}.items():
        (remote / name).write_bytes(data)
    metadata = {
        "isImmutable": True,
        "isDraft": False,
        "isPrerelease": False,
        "assets": [{"name": name} for name in (*FILES, RECEIPT)],
    }
    (remote / "metadata.json").write_text(json.dumps(metadata))
    driver = remote / "driver.py"
    driver.write_text(DRIVER)
    executable = remote / "gh"
    executable.write_text('#!/bin/sh\nexec "$REGISTRY_PYTHON" "$REGISTRY_GH_DRIVER" "$@"\n')
    executable.chmod(0o700)
    monkeypatch.setenv("PATH", str(remote) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("REGISTRY_FIXTURE", str(remote))
    monkeypatch.setenv("REGISTRY_PYTHON", sys.executable)
    monkeypatch.setenv("REGISTRY_GH_DRIVER", str(driver))
    return remote


def _prepare(remote: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  Fixed local shell entry point and synthetic arguments.
        [
            "/bin/bash",
            str(REPOSITORY / "tools/prepare_registry_assets.sh"),
            "synthetic/example",
            "v0.9.0",
            "dist",
        ],
        cwd=remote.parent,
        check=False,
        text=True,
        capture_output=True,
    )


def _calls(remote: Path) -> list[list[str]]:
    return [json.loads(line) for line in (remote / "calls.jsonl").read_text().splitlines()]


def test_acquisition_verifies_the_receipt_and_commits_only_the_pair(remote: Path) -> None:
    result = _prepare(remote)
    assert result.returncode == 0, result.stderr
    destination = remote.parent / "dist"
    assert {path.name: path.read_bytes() for path in destination.iterdir()} == FILES
    calls = _calls(remote)
    assert [call[-1] for call in calls if call[0] == "download"] == [*FILES, RECEIPT]
    assert [Path(call[1]).name for call in calls if call[0] == "verify-asset"] == [*FILES, RECEIPT]
    assert not list(remote.parent.glob(".odfa11y-registry-*"))


@pytest.mark.parametrize("defect", ["stale", "missing", "extra entry"])
def test_failed_checksum_receipts_never_publish_the_pair(remote: Path, defect: str) -> None:
    receipt = remote / RECEIPT
    match defect:
        case "stale":
            receipt.write_bytes(
                _receipt({name: data + b"other build" for name, data in FILES.items()})
            )
        case "missing":
            receipt.unlink()
        case "extra entry":
            receipt.write_bytes(_receipt({**FILES, "extra.whl": b"unexpected"}))
    result = _prepare(remote)
    if defect == "missing":
        assert result.returncode == 5
    else:
        assert result.returncode == 1
        assert "SHA256SUMS does not match" in result.stderr
    assert not (remote.parent / "dist").exists()
    assert not list(remote.parent.glob(".odfa11y-registry-*"))


@pytest.mark.parametrize("failure", ["download", "verify-asset"])
def test_second_asset_failure_leaves_the_same_destination_available_for_retry(
    remote: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    archive = remote / ARCHIVE
    if failure == "download":
        archive.unlink()
    else:
        monkeypatch.setenv("REJECT_ASSET", ARCHIVE)
    result = _prepare(remote)
    assert result.returncode == (5 if failure == "download" else 6)
    assert next(Path(call[1]).name for call in _calls(remote) if call[0] == "verify-asset") == WHEEL
    assert not (remote.parent / "dist").exists()
    assert not list(remote.parent.glob(".odfa11y-registry-*"))
    archive.write_bytes(FILES[ARCHIVE])
    monkeypatch.delenv("REJECT_ASSET", raising=False)
    retried = _prepare(remote)
    assert retried.returncode == 0, retried.stderr
    assert (remote.parent / "dist" / ARCHIVE).read_bytes() == FILES[ARCHIVE]


def test_rejected_receipt_attestation_leaves_no_output(
    remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REJECT_ASSET", RECEIPT)
    assert _prepare(remote).returncode == 6
    assert not (remote.parent / "dist").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"isImmutable": False},
        {"isDraft": True},
        {"isPrerelease": True},
        {"assets": [{"name": WHEEL}, {"name": ARCHIVE}]},
    ],
)
def test_invalid_release_state_or_inventory_stops_before_downloading(
    remote: Path, change: dict
) -> None:
    metadata = remote / "metadata.json"
    metadata.write_text(json.dumps(json.loads(metadata.read_text()) | change))
    assert _prepare(remote).returncode == 1
    assert [call[0] for call in _calls(remote)] == ["view"]
    assert not (remote.parent / "dist").exists()


def test_destination_created_during_verification_is_preserved(
    remote: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CREATE_DEST_ON_VERIFY", RECEIPT)
    result = _prepare(remote)
    assert result.returncode == 1
    assert "fresh directory" in result.stderr
    assert list((remote.parent / "dist").iterdir()) == []


def test_preexisting_destination_is_unchanged_and_skips_downloads(remote: Path) -> None:
    destination = remote.parent / "dist"
    destination.mkdir()
    previous = destination / WHEEL
    previous.write_bytes(b"Previous output")
    assert _prepare(remote).returncode == 1
    assert previous.read_bytes() == b"Previous output"
    assert not (remote / "calls.jsonl").exists()
