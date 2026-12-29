# SPDX-License-Identifier: AGPL-3.0-only
"""Failed state queries and identity mismatches must never authorize releases."""

import hashlib
import json
from types import SimpleNamespace
lazy from pathlib import Path

import pytest

from tools import github_release as releases
from tools.github_release import ReleaseExpectation, require_absent, verify_release
from tools.release_artifacts import read_draft_bundle

TARGET = "a" * 40
DISTRIBUTIONS = {"candidate.whl": b"wheel", "candidate.tar.gz": b"source"}
NOTES = "Exact notes → retained\r\n".encode()


def _checksums(distributions: dict[str, bytes]) -> bytes:
    return b"".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()
        for name, data in distributions.items()
    )


def _qualify(directory: Path, notes: bytes = NOTES) -> str:
    (directory / "release-notes.md").write_bytes(notes)
    receipt = (
        json.dumps(
            {
                "format": "odfa11y-draft-qualification/1",
                "version": "0.7.0",
                "notes_sha256": hashlib.sha256(notes).hexdigest(),
                "checksums_sha256": hashlib.sha256(
                    (directory / "SHA256SUMS").read_bytes()
                ).hexdigest(),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )
    (directory / "qualification.json").write_bytes(receipt)
    return hashlib.sha256(receipt).hexdigest()


def _identity(directory: Path) -> str:
    return hashlib.sha256((directory / "qualification.json").read_bytes()).hexdigest()


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    directory = tmp_path / "draft"
    directory.mkdir()
    for name, data in DISTRIBUTIONS.items():
        (directory / name).write_bytes(data)
    (directory / "SHA256SUMS").write_bytes(_checksums(DISTRIBUTIONS))
    _qualify(directory)
    return directory


@pytest.fixture
def expected(bundle: Path) -> ReleaseExpectation:
    return ReleaseExpectation(
        TARGET, read_draft_bundle(bundle, tag="v0.7.0", expected_identity=_identity(bundle))
    )


def _assets(expected: ReleaseExpectation) -> list[dict[str, object]]:
    return [
        {"name": name, "id": index, "size": len(data)}
        for index, (name, data) in enumerate(expected.bundle.assets.items(), 1)
    ]


def _downloads(monkeypatch: pytest.MonkeyPatch, expected: ReleaseExpectation) -> list[int]:
    downloads = []
    data = list(expected.bundle.assets.values())

    def response(command, **_kwargs):
        index = int(command[2].rsplit("/", 1)[-1])
        downloads.append(index)
        return SimpleNamespace(stdout=data[index - 1])

    monkeypatch.setattr(releases.subprocess, "run", response)
    return downloads


def install_api(monkeypatch: pytest.MonkeyPatch, refs: object, published: object) -> None:
    def response(_: str, endpoint: str, *, paginate: bool = False) -> object:
        assert paginate
        return refs if endpoint.startswith("git/") else published

    monkeypatch.setattr(releases, "query_json", response)


@pytest.mark.parametrize("refs", [[[]], [[{"ref": "refs/tags/v0.7.0-other", "object": {}}]]])
def test_successful_exact_absence_allows_creation(
    monkeypatch: pytest.MonkeyPatch, refs: object
) -> None:
    install_api(monkeypatch, refs, [[]])
    require_absent("owner/repo", "v0.7.0")


@pytest.mark.parametrize("draft", [False, True])
def test_published_or_draft_release_rejects_creation(
    monkeypatch: pytest.MonkeyPatch, *, draft: bool
) -> None:
    install_api(monkeypatch, [[]], [[{"tag_name": "v0.7.0", "draft": draft}]])
    with pytest.raises(ValueError, match="already exists"):
        require_absent("owner/repo", "v0.7.0")


def test_existing_exact_tag_rejects_creation(monkeypatch: pytest.MonkeyPatch) -> None:
    install_api(monkeypatch, [[{"ref": "refs/tags/v0.7.0", "object": {}}]], [[]])
    with pytest.raises(ValueError, match="already exists"):
        require_absent("owner/repo", "v0.7.0")


@pytest.mark.parametrize("invalid", [None, {}, [], [None], [[None]], [[{"wrong": "record"}]]])
def test_malformed_or_incomplete_queries_cannot_be_absence(
    monkeypatch: pytest.MonkeyPatch, invalid: object
) -> None:
    install_api(monkeypatch, invalid, [[]])
    with pytest.raises(ValueError, match=r"GitHub|Release"):
        require_absent("owner/repo", "v0.7.0")


@pytest.mark.parametrize(
    "exception",
    [
        OSError("transport"),
        releases.subprocess.CalledProcessError(1, ["gh", "api"]),
        ValueError("parse"),
    ],
)
def test_authentication_transport_server_and_parse_failure_abort(
    monkeypatch: pytest.MonkeyPatch, exception: Exception
) -> None:
    def fail(*_: object, **__: object) -> object:
        raise exception

    monkeypatch.setattr(releases, "query_json", fail)
    with pytest.raises(type(exception)):
        require_absent("owner/repo", "v0.7.0")


@pytest.mark.parametrize(
    "change",
    [{}, {"target_commitish": "b" * 40}, {"body": "Altered"}, {"assets": []}, {"draft": False}],
)
def test_created_draft_binds_target_notes_and_exact_asset_bytes(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, object], expected: ReleaseExpectation
) -> None:
    release = {
        "tag_name": "v0.7.0",
        "draft": True,
        "target_commitish": TARGET,
        "body": expected.bundle.notes,
        "assets": _assets(expected),
    }
    release.update(change)
    install_api(monkeypatch, [[]], [[release]])
    _downloads(monkeypatch, expected)
    if change:
        with pytest.raises(ValueError, match=r"GitHub|Release"):
            verify_release("owner/repo", expected, draft=True)
    else:
        verify_release("owner/repo", expected, draft=True)


def test_downloaded_bytes_are_compared_independently_of_declared_size(
    monkeypatch: pytest.MonkeyPatch,
    expected: ReleaseExpectation,
) -> None:
    release = {
        "tag_name": "v0.7.0",
        "draft": True,
        "target_commitish": TARGET,
        "body": expected.bundle.notes,
        "assets": _assets(expected),
    }
    install_api(monkeypatch, [[]], [[release]])
    monkeypatch.setattr(
        releases.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=b"other"),
    )
    with pytest.raises(ValueError, match="Downloaded"):
        verify_release("owner/repo", expected, draft=True)


@pytest.mark.parametrize("commit", [TARGET, "b" * 40])
def test_published_tag_must_peel_to_the_tested_commit(
    monkeypatch: pytest.MonkeyPatch, commit: str, expected: ReleaseExpectation
) -> None:
    def response(_: str, endpoint: str, *, paginate: bool = False) -> object:
        if endpoint.startswith("releases?"):
            return [
                [
                    {
                        "tag_name": "v0.7.0",
                        "draft": False,
                        "target_commitish": TARGET,
                        "body": expected.bundle.notes,
                        "assets": _assets(expected),
                    }
                ]
            ]
        if endpoint.startswith("git/matching-"):
            assert paginate
            return [[{"ref": "refs/tags/v0.7.0", "object": {"type": "tag", "sha": "c" * 40}}]]
        return {"object": {"type": "commit", "sha": commit}}

    monkeypatch.setattr(releases, "query_json", response)
    _downloads(monkeypatch, expected)
    if commit == TARGET:
        verify_release("owner/repo", expected, draft=False)
    else:
        with pytest.raises(ValueError, match="peel"):
            verify_release("owner/repo", expected, draft=False)


def test_api_process_failure_is_not_discarded_by_the_query_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failed_process(*_args: object, **kwargs: object) -> object:
        assert kwargs["check"] is True
        raise releases.subprocess.CalledProcessError(1, ["gh", "api"])

    monkeypatch.setattr(releases.subprocess, "run", failed_process)
    with pytest.raises(releases.subprocess.CalledProcessError):
        require_absent("owner/repo", "v0.7.0")


def _draft_args(bundle: Path, *, tag: str = "v0.7.0", identity: str | None = None) -> list[str]:
    return [
        "github_release",
        "draft",
        "owner/repo",
        tag,
        "--target",
        TARGET,
        "--bundle",
        str(bundle),
        "--expect-identity",
        identity or _identity(bundle),
    ]


def _preflight_args(bundle: Path, identity: str | None = None) -> list[str]:
    return [
        "github_release",
        "preflight",
        "--tag",
        "v0.7.0",
        "--bundle",
        str(bundle),
        "--expect-identity",
        identity or _identity(bundle),
    ]


def _no_remote(*_args, **_kwargs):
    pytest.fail("A failed preflight must not query GitHub.")


def test_cli_validates_bundle_before_verifying_exact_remote_downloads(
    bundle: Path, expected: ReleaseExpectation, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.argv", _draft_args(bundle))
    release = {
        "tag_name": "v0.7.0",
        "draft": True,
        "target_commitish": TARGET,
        "body": NOTES.decode(),
        "assets": _assets(expected),
    }
    install_api(monkeypatch, [[]], [[release]])
    downloads = _downloads(monkeypatch, expected)
    assert releases.main() == 0
    assert downloads == [1, 2, 3]


def test_local_preflight_lists_only_validated_members(
    bundle: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", _preflight_args(bundle))
    monkeypatch.setattr(releases, "query_json", _no_remote)
    assert releases.main() == 0
    assert capsys.readouterr().out.splitlines() == [
        "wheel=candidate.whl",
        "archive=candidate.tar.gz",
        "checksums=SHA256SUMS",
        "notes=release-notes.md",
        f"identity={_identity(bundle)}",
    ]


@pytest.mark.parametrize("defect", ["stale", "missing", "extra", "duplicate"])
@pytest.mark.parametrize("mode", ["preflight", "draft"])
def test_checksum_inconsistency_refuses_before_emitting_paths_or_querying_remote(
    bundle: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    defect: str,
    mode: str,
) -> None:
    receipt = _checksums(DISTRIBUTIONS)
    wheel, archive = receipt.splitlines(keepends=True)
    match defect:
        case "stale":
            receipt = _checksums({
                name: data + b"alternative" for name, data in DISTRIBUTIONS.items()
            })
        case "missing":
            receipt = wheel
        case "extra":
            receipt += _checksums({"extra.txt": b"extra"})
        case "duplicate":
            receipt = wheel + wheel + archive
    (bundle / "SHA256SUMS").write_bytes(receipt)
    args = _draft_args(bundle) if mode == "draft" else _preflight_args(bundle)
    monkeypatch.setattr("sys.argv", args)
    monkeypatch.setattr(releases, "query_json", _no_remote)
    assert releases.main() == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "SHA256SUMS does not match" in output.err


@pytest.mark.parametrize(
    "defect", ["missing", "extra", "wrong notes name", "multiple wheels", "symlink"]
)
def test_wrong_bundle_members_refuse_before_remote_calls(
    bundle: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, defect: str
) -> None:
    notes = bundle / "release-notes.md"
    match defect:
        case "missing":
            notes.unlink()
        case "extra":
            (bundle / ".gitignore").write_bytes(b"*")
        case "wrong notes name":
            notes.rename(bundle / "wrong.md")
        case "multiple wheels":
            notes.rename(bundle / "another.whl")
        case "symlink":
            outside = notes.rename(tmp_path / "elsewhere.md")
            try:
                notes.symlink_to(outside)
            except (OSError, NotImplementedError) as error:
                pytest.skip(str(error))
    monkeypatch.setattr("sys.argv", _draft_args(bundle))
    monkeypatch.setattr(releases, "query_json", _no_remote)
    assert releases.main() == 1


@pytest.mark.parametrize("option", ["--directory", "--checksums", "--notes"])
def test_mixed_source_cli_options_are_retired(
    bundle: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    monkeypatch.setattr("sys.argv", [*_draft_args(bundle), option, "other"])
    monkeypatch.setattr(releases, "query_json", _no_remote)
    with pytest.raises(SystemExit) as failure:
        releases.main()
    assert failure.value.code == 2


@pytest.mark.parametrize("stage", ["preflight", "absent", "draft"])
@pytest.mark.parametrize("change", ["previous notes", "coherent notes", "coherent pair", "tag"])
def test_qualified_release_identity_refuses_changes_before_github_calls(
    bundle: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stage: str,
    change: str,
) -> None:
    identity = _identity(bundle)
    tag = "v0.7.0"
    match change:
        case "previous notes":
            (bundle / "release-notes.md").write_bytes(b"## [0.6.0] - 2026-01-01\n")
            failure = "does not match the exact notes"
        case "coherent notes":
            assert _qualify(bundle, NOTES + b"Same-version correction\n") != identity
            failure = "identity changed"
        case "coherent pair":
            altered = {name: data + b"other build" for name, data in DISTRIBUTIONS.items()}
            for name, data in altered.items():
                (bundle / name).write_bytes(data)
            (bundle / "SHA256SUMS").write_bytes(_checksums(altered))
            assert _qualify(bundle) != identity
            failure = "identity changed"
        case "tag":
            tag = "v0.6.0"
            failure = "does not match the qualified package version"
        case _:
            pytest.fail(f"Unknown control: {change}")

    options = ["--bundle", str(bundle), "--expect-identity", identity]
    match stage:
        case "preflight":
            args = ["github_release", "preflight", "--tag", tag, *options]
        case "absent":
            args = ["github_release", "absent", "owner/repo", tag, *options]
        case _:
            args = _draft_args(bundle, tag=tag, identity=identity)
    monkeypatch.setattr("sys.argv", args)
    monkeypatch.setattr(releases, "query_json", _no_remote)
    assert releases.main() == 1
    output = capsys.readouterr()
    assert not output.out
    assert failure in output.err


def test_pre_identity_bundle_must_be_requalified(
    bundle: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    identity = _identity(bundle)
    (bundle / "qualification.json").unlink()
    monkeypatch.setattr("sys.argv", _preflight_args(bundle, identity))
    monkeypatch.setattr(releases, "query_json", _no_remote)
    assert releases.main() == 1
    assert "Requalify the draft bundle" in capsys.readouterr().err
