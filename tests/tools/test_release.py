# SPDX-License-Identifier: AGPL-3.0-only
"""Negative controls for tag and release-artifact identity."""

import hashlib
import importlib
import io
import json
import subprocess
import tarfile
import tomllib
import zipfile
from dataclasses import dataclass, field
lazy from pathlib import Path

import pytest

import odfa11y
from odfa11y import __version__
from odfa11y.errors import OutputOccupied
from tests.fixtures.paths import REPOSITORY
from tools import check_release as release_checks
from tools import release_artifacts, source_inventory
from tools.check_release import check_release
from tools.source_inventory import distribution_sources, source_files

ROOT = REPOSITORY
NOTICE = "src/odfa11y/odf/schemas/NOTICE.txt"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
LICENSE_EXPRESSION = PROJECT["license"]
MATHML_NOTICE = "src/odfa11y/odf/schemas/mathml/NOTICE.txt"
MATHML_MODULE = "odfa11y/odf/schemas/mathml/mathml3-strict-content.rng"


@dataclass(frozen=True)
class Variant:
    """How a synthetic release differs from a correct one."""

    version: str = __version__
    license_name: str = LICENSE_EXPRESSION
    wheel_files: dict[str, bytes | None] = field(default_factory=dict)
    sdist_files: dict[str, bytes | None] = field(default_factory=dict)


def _distributions(directory: Path, variant: Variant | None = None) -> None:
    variant = variant or Variant()
    metadata = (
        f"Name: odfa11y\nVersion: {variant.version}\nRequires-Python: >=3.15\n"
        f"License-Expression: {variant.license_name}\n"
    )
    files: dict[str, bytes | None] = {
        path.relative_to(ROOT / "src").as_posix(): path.read_bytes()
        for path in (ROOT / "src/odfa11y").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    files["odfa11y.dist-info/METADATA"] = metadata.encode()
    members: dict[str, bytes | None] = dict(distribution_sources(ROOT))
    members.update({
        f"src/{name}": data for name, data in files.items() if name.startswith("odfa11y/")
    })
    for relative in PROJECT["license-files"]:
        files[f"odfa11y.dist-info/licenses/{relative}"] = (ROOT / relative).read_bytes()
        members[relative] = (ROOT / relative).read_bytes()
    files.update(variant.wheel_files)
    with zipfile.ZipFile(directory / "odfa11y.whl", "w") as wheel:
        for name, data in files.items():
            if data is not None:
                wheel.writestr(name, data)
    with tarfile.open(directory / "odfa11y.tar.gz", "w:gz") as archive:
        members["PKG-INFO"] = metadata.encode()
        members.update(variant.sdist_files)
        for name, data in members.items():
            if data is not None:
                info = tarfile.TarInfo(f"odfa11y/{name}")
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))


def test_matching_release_metadata_is_accepted(tmp_path: Path) -> None:
    _distributions(tmp_path)
    assert check_release(f"v{__version__}", tmp_path).errors == []


def test_tag_must_match_source_version(tmp_path: Path) -> None:
    assert any("must match" in error for error in check_release("v9.9.9", tmp_path).errors)


@pytest.mark.parametrize(
    ("version", "license_name"), [("9.9.9", LICENSE_EXPRESSION), (__version__, "MIT")]
)
def test_inconsistent_distribution_metadata_is_rejected(
    tmp_path: Path, version: str, license_name: str
) -> None:
    _distributions(tmp_path, Variant(version=version, license_name=license_name))
    assert check_release(f"v{__version__}", tmp_path).errors


def test_missing_artifacts_are_rejected(tmp_path: Path) -> None:
    assert any(
        "exactly one" in error for error in check_release(f"v{__version__}", tmp_path).errors
    )


def test_an_altered_schema_notice_in_the_wheel_is_rejected(tmp_path: Path) -> None:
    _distributions(
        tmp_path, Variant(wheel_files={f"odfa11y.dist-info/licenses/{NOTICE}": b"altered"})
    )
    errors = check_release(f"v{__version__}", tmp_path).errors
    assert any("NOTICE.txt does not match" in error for error in errors)


def test_a_source_archive_without_the_schema_notice_is_rejected(tmp_path: Path) -> None:
    _distributions(tmp_path, Variant(sdist_files={NOTICE: None}))
    errors = check_release(f"v{__version__}", tmp_path).errors
    assert any("NOTICE.txt" in error for error in errors)


def test_an_altered_schema_notice_in_the_source_archive_is_rejected(tmp_path: Path) -> None:
    _distributions(tmp_path, Variant(sdist_files={NOTICE: b"altered"}))
    assert any("NOTICE.txt" in error for error in check_release(f"v{__version__}", tmp_path).errors)


def test_a_wheel_missing_a_package_file_is_rejected(tmp_path: Path) -> None:
    _distributions(tmp_path, Variant(wheel_files={"odfa11y/py.typed": None}))
    errors = check_release(f"v{__version__}", tmp_path).errors
    assert any("odfa11y/py.typed" in error for error in errors)


def test_a_wheel_with_an_unexpected_package_file_is_rejected(tmp_path: Path) -> None:
    _distributions(tmp_path, Variant(wheel_files={"odfa11y/stray_secrets.txt": b""}))
    errors = check_release(f"v{__version__}", tmp_path).errors
    assert any("stray_secrets.txt" in error for error in errors)


@pytest.mark.parametrize("resource", [MATHML_NOTICE, MATHML_MODULE])
@pytest.mark.parametrize("artifact", ["wheel", "sdist"])
def test_mathml_licenses_and_transitive_modules_must_ship(
    tmp_path: Path, resource: str, artifact: str
) -> None:
    if resource == MATHML_NOTICE:
        target = f"odfa11y.dist-info/licenses/{resource}" if artifact == "wheel" else resource
    else:
        target = resource if artifact == "wheel" else f"src/{resource}"
    variants = {
        "wheel": Variant(wheel_files={target: None}),
        "sdist": Variant(sdist_files={target: None}),
    }
    _distributions(tmp_path, variants[artifact])
    assert any(resource in error for error in check_release(f"v{__version__}", tmp_path).errors)


@pytest.mark.parametrize("artifact", ["wheel", "sdist"])
def test_altered_mathml_modules_fail_the_normative_digest(tmp_path: Path, artifact: str) -> None:
    variants = {
        "wheel": Variant(wheel_files={MATHML_MODULE: b"altered"}),
        "sdist": Variant(sdist_files={f"src/{MATHML_MODULE}": b"altered"}),
    }
    _distributions(tmp_path, variants[artifact])
    assert any(
        "normative digest" in error for error in check_release(f"v{__version__}", tmp_path).errors
    )


def test_release_version_uses_project_even_with_stale_runtime_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _distributions(tmp_path)
    with monkeypatch.context() as context:
        context.setattr(odfa11y, "__version__", "9.9.9")
        importlib.reload(release_checks)
        assert release_checks.check_release(f"v{PROJECT['version']}", tmp_path).errors == []
        assert release_checks.check_release("v9.9.9", tmp_path).errors
    importlib.reload(release_checks)


def test_nested_authored_pkg_info_is_not_distribution_metadata(tmp_path: Path) -> None:
    relative = "docs/PKG-INFO"
    authored = b"Authored documentation about package metadata, not generated metadata"
    _distributions(tmp_path, Variant(sdist_files={relative: authored}))
    errors = check_release(f"v{__version__}", tmp_path).errors
    assert any(relative in error for error in errors)
    assert not any("exactly one package metadata" in error for error in errors)


def test_production_stub_is_rejected_even_when_its_bytes_match_source(tmp_path: Path) -> None:
    stub = "odfa11y/cli/probe.pyi"
    source = tmp_path / "src" / stub
    source.parent.mkdir(parents=True)
    source.write_text("from odfa11y.odf import OdfDocument\n")
    provenance = tmp_path / "src/odfa11y/odf/schemas/PROVENANCE.toml"
    provenance.parent.mkdir(parents=True)
    provenance.touch()
    files = {stub: source.read_bytes(), "odfa11y/odf/schemas/PROVENANCE.toml": b""}
    errors = release_checks._package_errors(files, files, "Wheel")
    assert errors == [f"Wheel: Production type stubs are unsupported ({stub}). Use inline typing."]


def test_git_inventory_reports_stale_paths_and_excludes_unstaged_additions(
    tmp_path, monkeypatch
) -> None:
    (tmp_path / ".git").mkdir()
    replacement = tmp_path / "new.py"
    replacement.write_bytes(b"valid replacement")
    names = b"100644 object 0\told.py\0"

    def list_files(*_args, **_kwargs):
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=names)

    monkeypatch.setattr(source_inventory.subprocess, "run", list_files)
    with pytest.raises(source_inventory.SourceInventoryError, match="stage the intended paths"):
        source_files(tmp_path)
    (tmp_path / "old.py").write_bytes(b"tracked")
    assert source_files(tmp_path) == {"old.py": b"tracked"}
    names = b"100644 object 0\tnew.py\0"
    assert source_files(tmp_path) == {"new.py": b"valid replacement"}


@pytest.fixture
def notes_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, bytes]:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    _distributions(artifacts)
    with tarfile.open(artifacts / "odfa11y.tar.gz") as archive:
        archive.extractall(tmp_path, filter="data")
    root = tmp_path / "odfa11y"
    (root / "uv.lock").write_bytes(b"selected lock")
    (root / "tools").mkdir()
    (root / "tools/core_examples.py").write_bytes(b"selected examples")
    (root / "tools/installed_cli_examples.py").write_bytes(b"selected CLI examples")
    section = f"## [{PROJECT['version']}] - 2026-11-17\r\n\r\n- Invented **exact** notes.".encode()
    (root / "CHANGELOG.md").write_bytes(b"# Changelog\n\n" + section + b"\n\n## [0.0.1]\nOlder.\n")
    monkeypatch.setattr(release_checks, "__file__", str(root / "tools/check_release.py"))
    return root, artifacts, section


def _notes_git(root: Path, *arguments: str, expected: int = 0) -> bytes:
    command = [
        "git",
        "-c",
        "user.name=Notes Fixture",
        "-c",
        "user.email=notes@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.autocrlf=false",
        *arguments,
    ]
    result = subprocess.run(command, cwd=root, capture_output=True, check=False, timeout=30)  # noqa: S603  Fixed local Git test commands.
    assert result.returncode == expected, result.stderr
    return result.stdout


def test_unmerged_notes_are_optional_inputs_and_cannot_replace_existing_output(
    notes_checkout: tuple[Path, Path, bytes], tmp_path: Path
) -> None:
    root, artifacts, section = notes_checkout
    changelog = root / "CHANGELOG.md"
    clean = changelog.read_bytes()
    _notes_git(root, "init", "--initial-branch=main", "--quiet")
    _notes_git(root, "add", "--all")
    _notes_git(root, "commit", "--quiet", "-m", "Invented release inputs")
    _notes_git(root, "branch", "alternate")
    changelog.write_bytes(clean.replace(b"Invented", b"First"))
    _notes_git(root, "commit", "-qam", "Edit main notes")
    _notes_git(root, "switch", "--quiet", "alternate")
    changelog.write_bytes(clean.replace(b"Invented", b"Second"))
    _notes_git(root, "commit", "-qam", "Edit alternate notes")
    _notes_git(root, "switch", "--quiet", "main")
    _notes_git(root, "merge", "--no-edit", "alternate", expected=1)
    stages = _notes_git(root, "ls-files", "--unmerged", "--", "CHANGELOG.md")
    assert len(stages.splitlines()) == 3
    changelog.write_bytes(clean)  # It still has unresolved index stages.
    output = tmp_path / "notes.md"
    output.write_bytes(b"previous notes")
    before = {item.name: item.read_bytes() for item in artifacts.iterdir()}
    tag = f"v{PROJECT['version']}"
    assert check_release(tag, artifacts).errors == []
    assert "CHANGELOG.md" not in distribution_sources(root)
    with pytest.raises(
        source_inventory.SourceInventoryError, match=r"unmerged Git path: CHANGELOG\.md"
    ):
        check_release(tag, artifacts, notes_output=output)
    assert output.read_bytes() == b"previous notes"
    assert {item.name: item.read_bytes() for item in artifacts.iterdir()} == before
    assert _notes_git(root, "ls-files", "--unmerged", "--", "CHANGELOG.md") == stages
    _notes_git(root, "add", "--", "CHANGELOG.md")
    assert check_release(tag, artifacts, notes_output=output).errors == []
    assert output.read_bytes() == section + b"\n"


@pytest.mark.parametrize(
    "alias",
    [
        "wheel",
        "sdist",
        "manifest",
        "readme",
        "changelog",
        "lock",
        "examples",
        "cli-examples",
        "symlink",
        "hardlink",
        "symlink-parent",
    ],
)
def test_notes_destination_cannot_alias_any_release_input(
    notes_checkout: tuple[Path, Path, bytes], tmp_path: Path, alias: str
) -> None:
    root, artifacts, _ = notes_checkout
    protected = {
        "wheel": artifacts / "odfa11y.whl",
        "sdist": artifacts / "odfa11y.tar.gz",
        "manifest": root / "pyproject.toml",
        "readme": root / "README.md",
        "changelog": root / "CHANGELOG.md",
        "lock": root / "uv.lock",
        "examples": root / "tools/core_examples.py",
        "cli-examples": root / "tools/installed_cli_examples.py",
    }
    before = {path: path.read_bytes() for path in protected.values()}
    output = protected.get(alias, tmp_path / "notes.md")
    try:
        if alias == "symlink":
            output.symlink_to(protected["wheel"])
        elif alias == "hardlink":
            output.hardlink_to(protected["changelog"])
        elif alias == "symlink-parent":
            directory = tmp_path / "aliased-dist"
            directory.symlink_to(artifacts, target_is_directory=True)
            output = directory / "odfa11y.tar.gz"
    except (OSError, NotImplementedError) as error:
        pytest.skip(str(error))
    original_output = output.read_bytes()
    with pytest.raises(OutputOccupied, match="must differ"):
        check_release(
            f"v{PROJECT['version']}",
            artifacts,
            notes_output=output,
            qualify_build=alias in {"lock", "examples", "cli-examples"},
        )
    assert output.read_bytes() == original_output
    assert {path: path.read_bytes() for path in protected.values()} == before


def test_qualification_failure_preserves_existing_notes(
    notes_checkout: tuple[Path, Path, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, artifacts, _ = notes_checkout
    output = tmp_path / "notes.md"
    output.write_bytes(b"previous notes")

    def fail(_artifacts, *, project, inputs):
        assert output.read_bytes() == b"previous notes"
        message = "Late rebuild failure."
        raise ValueError(message)

    monkeypatch.setattr(release_checks, "qualify", fail)
    with pytest.raises(ValueError, match="Late rebuild failure"):
        check_release(None, artifacts, notes_output=output, qualify_build=True)
    assert output.read_bytes() == b"previous notes"


def test_full_release_commits_the_bundle_from_the_validated_snapshot(
    notes_checkout: tuple[Path, Path, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, artifacts, section = notes_checkout
    published = tmp_path / "draft"

    def qualify(pair, *, project, inputs):
        assert pair.originals == (artifacts / "odfa11y.whl", artifacts / "odfa11y.tar.gz")
        for captured, original in zip((pair.wheel, pair.archive), pair.originals, strict=True):
            assert captured.path != original
            assert captured.path.read_bytes() == original.read_bytes()
        assert project["version"] == PROJECT["version"]
        assert inputs["uv.lock"] == b"selected lock"
        assert inputs["tools/core_examples.py"] == b"selected examples"
        assert inputs["tools/installed_cli_examples.py"] == b"selected CLI examples"
        assert inputs["pyproject.toml"] == (source / "pyproject.toml").read_bytes()
        assert not published.exists()
        (source / "CHANGELOG.md").write_bytes(b"Later changelog change")
        (source / "pyproject.toml").write_bytes(b"Later project change")

    monkeypatch.setattr(release_checks, "qualify", qualify)
    result = check_release(None, artifacts, qualify_build=True, draft_bundle=published)
    assert result.errors == []
    originals = {path.name: path.read_bytes() for path in artifacts.iterdir()}
    checksums = (published / "SHA256SUMS").read_text().splitlines()
    assert len(checksums) == len(originals)
    assert {name: digest for digest, name in (line.split("  ") for line in checksums)} == {
        name: hashlib.sha256(data).hexdigest() for name, data in originals.items()
    }
    qualification = (published / "qualification.json").read_bytes()
    assert result.draft_identity == hashlib.sha256(qualification).hexdigest()
    assert json.loads(qualification) == {
        "format": "odfa11y-draft-qualification/1",
        "version": PROJECT["version"],
        "notes_sha256": hashlib.sha256(section + b"\n").hexdigest(),
        "checksums_sha256": hashlib.sha256((published / "SHA256SUMS").read_bytes()).hexdigest(),
    }
    assert {path.name: path.read_bytes() for path in published.iterdir()} == {
        **originals,
        "qualification.json": qualification,
        "release-notes.md": section + b"\n",
        "SHA256SUMS": (published / "SHA256SUMS").read_bytes(),
    }


@pytest.mark.parametrize("boundary", ["inventory", "qualification"])
def test_release_refuses_replaced_originals_after_checking_owned_bytes(
    notes_checkout: tuple[Path, Path, bytes],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    _, directory, _ = notes_checkout
    notes = tmp_path / "notes.md"
    notes.write_bytes(b"previous notes")
    published = tmp_path / "qualified"
    originals = {path.name: path.read_bytes() for path in directory.iterdir()}
    replacement = tmp_path / "replacement"
    replacement.mkdir()
    metadata = (
        f"Name: odfa11y\nVersion: {__version__}\nRequires-Python: >=3.15\n"
        f"License-Expression: {LICENSE_EXPRESSION}\n\nAlternate notes fixture\n"
    )
    _distributions(
        replacement,
        Variant(
            wheel_files={"odfa11y.dist-info/METADATA": metadata.encode()},
            sdist_files={"README.md": b"Alternate notes fixture"},
        ),
    )
    alternate = {path.name: path.read_bytes() for path in replacement.iterdir()}
    assert all(originals[name] != data for name, data in alternate.items())
    check = release_checks._check_artifacts

    def swap():
        for path in replacement.iterdir():
            path.replace(directory / path.name)

    def checked(wheel, archive, inputs, project):
        errors = check(wheel, archive, inputs, project)
        assert errors == []
        if boundary == "inventory":
            swap()
        return errors

    def qualify(pair, *, project, inputs):
        if boundary == "qualification":
            swap()
        assert pair.wheel.path.read_bytes() == originals[pair.wheel.path.name]
        assert pair.archive.path.read_bytes() == originals[pair.archive.path.name]

    monkeypatch.setattr(release_checks, "_check_artifacts", checked)
    monkeypatch.setattr(release_checks, "qualify", qualify)
    with pytest.raises(ValueError, match="changed after capture"):
        check_release(None, directory, qualify_build=True, draft_bundle=published)
    assert notes.read_bytes() == b"previous notes"
    assert not published.exists()
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == alternate


def test_invalid_standalone_notes_destination_refuses_before_qualification(
    notes_checkout: tuple[Path, Path, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, directory, _ = notes_checkout
    target = tmp_path / "not-a-file"
    target.mkdir()

    def qualify(*_args, **_kwargs):
        pytest.fail("invalid output should be refused before qualification")

    monkeypatch.setattr(release_checks, "qualify", qualify)
    with pytest.raises(OutputOccupied, match="regular file"):
        check_release(None, directory, notes_output=target, qualify_build=True)
    assert target.is_dir()


def test_notes_write_failure_leaves_no_draft_bundle(
    notes_checkout: tuple[Path, Path, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, directory, _ = notes_checkout
    bundle = tmp_path / "draft"
    changelog = (source / "CHANGELOG.md").read_bytes()
    originals = {path.name: path.read_bytes() for path in directory.iterdir()}
    written = release_artifacts.publish_bytes

    def write(path, data):
        if path.name == "release-notes.md":
            assert not bundle.exists()
            assert {entry.name: entry.read_bytes() for entry in path.parent.iterdir()} == originals
            message = "Injected notes write failure"
            raise PermissionError(message)
        written(path, data)

    monkeypatch.setattr(release_checks, "qualify", lambda *args, **kwargs: None)
    monkeypatch.setattr(release_artifacts, "publish_bytes", write)
    with pytest.raises(PermissionError, match="Injected notes write failure"):
        check_release(None, directory, qualify_build=True, draft_bundle=bundle)
    assert not bundle.exists()
    assert not list(tmp_path.glob("odfa11y-draft-*"))
    assert (source / "CHANGELOG.md").read_bytes() == changelog
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == originals


@pytest.mark.parametrize("collision", ["directory", "artifact", "symlink"])
def test_draft_bundle_refuses_an_existing_destination(
    notes_checkout: tuple[Path, Path, bytes],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    collision: str,
) -> None:
    _, directory, _ = notes_checkout
    artifact = directory / "odfa11y.whl"
    original = artifact.read_bytes()
    bundle = tmp_path / "draft"
    original_link = None
    match collision:
        case "directory":
            bundle.mkdir()
        case "artifact":
            bundle = artifact
        case "symlink":
            try:
                bundle.symlink_to(artifact)
            except (OSError, NotImplementedError) as error:
                pytest.skip(str(error))
            original_link = bundle.readlink()
    monkeypatch.setattr(release_checks, "qualify", lambda *args, **kwargs: None)
    with pytest.raises(OutputOccupied, match="fresh output directory"):
        check_release(None, directory, qualify_build=True, draft_bundle=bundle)
    assert artifact.read_bytes() == original
    if collision == "directory":
        assert list(bundle.iterdir()) == []
    if original_link is not None:
        assert bundle.readlink() == original_link
