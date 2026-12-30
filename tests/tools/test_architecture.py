# SPDX-License-Identifier: AGPL-3.0-only
"""Verify independent package imports and the presentation-free application API."""

import importlib
import shutil
import subprocess
import sys
import tomllib

import pytest

from odfa11y import api
from tests.fixtures.paths import REPOSITORY
from tools.architecture import (
    BoundaryError,
    _check_minimum_policy,
    _check_presentation,
    _check_presentation_policy,
    _check_review_sheet_policy,
    _checked_sources,
    _owners,
    check_source,
)

ROOT = REPOSITORY


@pytest.mark.parametrize(
    "module",
    [
        "odfa11y.pdf.fidelity",
        "odfa11y.families.probes",
        "odfa11y.concepts",
        "odfa11y.odf.styles",
        "odfa11y.run",
    ],
)
def test_package_initializers_allow_independent_import_order(module: str) -> None:
    result = subprocess.run(  # noqa: S603  Module names are fixed test parameters and Python is explicit.
        [
            sys.executable,
            "-c",
            (
                f"import {module}; import sys; "
                "assert 'odfa11y.cli' not in sys.modules; "
                "assert 'odfa11y.evidence.review_sheet' not in sys.modules"
            ),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout


def test_production_interfaces_match_source_owners() -> None:
    assert check_source(ROOT).as_posix() == "src/odfa11y"


def test_offline_review_sheet_visibility_cannot_open_to_pure_run_code() -> None:
    config = tomllib.loads((ROOT / "tach.toml").read_text())
    owner = next(
        item for item in config["modules"] if item["path"] == "odfa11y.evidence.review_sheet"
    )
    owner["visibility"].append("odfa11y.run")
    with pytest.raises(BoundaryError, match="Only application composition"):
        _check_review_sheet_policy(config["modules"], "odfa11y")


def test_tach_rejects_review_adapter_peer_policy_and_private_access(tmp_path) -> None:
    shutil.copytree(ROOT / "src", tmp_path / "src", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(ROOT / "tach.toml", tmp_path / "tach.toml")
    shutil.copyfile(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    package = tmp_path / "src" / "odfa11y"
    paths = {
        "cli/report_peer.py": "from odfa11y.evidence.review_sheet import render_review",
        "run/policy_direction.py": "from odfa11y.evidence.review_sheet import render_review",
        "application/private_access.py": "from odfa11y.evidence.review_sheet import _literal",
    }
    for path, content in paths.items():
        (package / path).write_text(content + "\n", encoding="utf-8")
    failure = subprocess.run(
        [sys.executable, "-m", "tach", "check", "--dependencies", "--interfaces"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert failure.returncode != 0
    diagnostic = failure.stdout + failure.stderr
    for path in paths:
        assert path in diagnostic.replace("\\", "/"), diagnostic
    assert "_literal" in diagnostic


@pytest.mark.parametrize("package", ["audit", "run", "batch", "remediate"])
def test_facade_does_not_shadow_imported_subpackages(package: str) -> None:
    root = importlib.import_module("odfa11y")
    module = importlib.import_module(f"odfa11y.{package}")
    assert getattr(root, package) is module
    operation = "preview_remediation" if package == "remediate" else package
    assert callable(getattr(api, operation))


@pytest.mark.parametrize(
    "source",
    [
        "import odfa11y.api as surface\nvalue = surface._batch\n",
        "import odfa11y.api as surface\nother = surface\nvalue = other._batch\n",
        (
            "import odfa11y.api as surface\nimport math as local\n"
            "local = surface\nvalue = local._batch\n"
        ),
        "lazy from ...api import _batch as private\n",
        "from odfa11y import api\nvalue = api._batch\n",
        "import odfa11y.api\nvalue = odfa11y.api._batch\n",
        'from importlib import import_module as load\nload("odfa11y.odf")\n',
        'from importlib import __import__ as load\nload("odfa11y.odf")\n',
        'import importlib as lib\nloader = getattr(lib, "import_module")\n',
        'import importlib as loading\nother = loading\nother.import_module("odfa11y.odf")\n',
        'import odfa11y.api as surface\ngetattr(surface, "_batch")\n',
        '__import__("odfa11y.odf")\n',
    ],
)
def test_cli_surface_checks_static_paths_tach_can_miss(tmp_path, source: str) -> None:
    path = tmp_path / "probe.py"
    path.write_text(source)
    with pytest.raises(BoundaryError):
        _check_presentation(path, "odfa11y.cli.nested", "odfa11y.api", {"batch"})


@pytest.mark.parametrize(
    "source",
    [
        "from odfa11y import api\noperation = api.run\n",
        (
            "import odfa11y.api as api\noperation = api.run\n"
            "def real_part(api: int) -> int:\n    return api.real\n"
        ),
        "import odfa11y.api as api\noperation = lambda api: api.real\nother = api.run\n",
        "import odfa11y.api as api\ndef load(api=api.run):\n    return api\n",
        "lazy from ...api import run as operation\n",
    ],
)
def test_facade_binding_allows_public_members_and_unrelated_parameter_scopes(
    tmp_path, source: str
) -> None:
    path = tmp_path / "probe.py"
    path.write_text(source)
    _check_presentation(path, "odfa11y.cli.nested", "odfa11y.api", {"run"})


@pytest.mark.parametrize(
    "source",
    [
        "import odfa11y.api as api\napi = 1\n",
        "import odfa11y.api as api\ndef bad():\n    global api\n    return api.run\n",
        "import odfa11y.api as api\ndef bad():\n    return api._batch\n",
        "import odfa11y.api as api\napi.run = None\n",
        "def bad():\n    import odfa11y.api as api\n    return api.run\n",
        "import odfa11y.api as api\ndef bad():\n    return api\n",
        "import odfa11y.api as api\nimport math as api\n",
        "import odfa11y.api as api\ndef bad(x=api._batch):\n    return x\n",
    ],
)
def test_facade_module_binding_cannot_be_captured_or_changed(tmp_path, source: str) -> None:
    path = tmp_path / "probe.py"
    path.write_text(source)
    with pytest.raises(BoundaryError):
        _check_presentation(path, "odfa11y.cli", "odfa11y.api", {"run"})


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("exact", False),
        ("ignore_type_checking_imports", True),
        ("layers_explicit_depends_on", False),
        ("respect_gitignore", True),
    ],
)
def test_minimum_policy_rejects_weakened_scanning(name: str, value: bool) -> None:
    config = tomllib.loads((ROOT / "tach.toml").read_text())
    config[name] = value
    with pytest.raises(BoundaryError, match=name):
        _check_minimum_policy(config)


def test_minimum_policy_rejects_opened_facade() -> None:
    config = tomllib.loads((ROOT / "tach.toml").read_text())
    config["layers"][1]["closed"] = False
    with pytest.raises(BoundaryError, match="closed facade"):
        _check_minimum_policy(config)


def test_owner_dependencies_must_be_declared_even_when_empty() -> None:
    assert _owners([{"path": "pkg", "depends_on": []}]) == {"pkg"}
    with pytest.raises(BoundaryError, match="explicit depends_on"):
        _owners([{"path": "pkg"}])


def test_production_inventory_rejects_split_tach_policy(tmp_path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "tach.domain.toml").write_text("[root]\n")
    with pytest.raises(BoundaryError, match=r"Production policy belongs in tach\.toml"):
        list(_checked_sources(tmp_path, package, {"pkg"}, "pkg"))


@pytest.mark.parametrize("layer", ["application", "presentation"])
def test_cli_descendants_cannot_be_registered_as_separate_owners(layer: str) -> None:
    config = tomllib.loads((ROOT / "tach.toml").read_text())
    config["modules"].append({"path": "odfa11y.cli.data_probe", "layer": layer, "depends_on": []})
    with pytest.raises(BoundaryError, match=r"Presentation|subdivided"):
        _check_presentation_policy(config["modules"], "odfa11y")


@pytest.mark.parametrize(
    ("name", "allowance"), [("cli", None), ("cli", ["wcwidth", "lxml"]), ("__main__", ["wcwidth"])]
)
def test_presentation_external_allowance_is_fixed_by_role(
    name: str, allowance: list[str] | None
) -> None:
    config = tomllib.loads((ROOT / "tach.toml").read_text())
    modules = config["modules"]
    owner = next(item for item in modules if item["path"] == f"odfa11y.{name}")
    if allowance is None:
        del owner["depends_on_external"]
    else:
        owner["depends_on_external"] = allowance
    with pytest.raises(BoundaryError, match="external imports"):
        _check_presentation_policy(modules, "odfa11y")


@pytest.mark.parametrize(("key", "value"), [("exclude", "unlisted"), ("rename", "unlisted:lxml")])
def test_minimum_policy_rejects_external_suppressions(key: str, value: str) -> None:
    config = tomllib.loads((ROOT / "tach.toml").read_text())
    config["external"] = {key: [value]}
    with pytest.raises(BoundaryError, match="require an approved policy"):
        _check_minimum_policy(config)
