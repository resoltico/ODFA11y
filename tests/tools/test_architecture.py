# SPDX-License-Identifier: AGPL-3.0-only
"""Verify independent package imports and the presentation-free root API."""

import subprocess
import sys
import tomllib

import pytest

import odfa11y as api
from tests.fixtures.paths import REPOSITORY
from tools.architecture import (
    BoundaryError,
    _check_minimum_policy,
    _check_presentation,
    _check_presentation_policy,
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
            f"import {module}; import sys; assert 'odfa11y.cli' not in sys.modules",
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


@pytest.mark.parametrize("operation", ["audit", "run", "batch", "remediate"])
def test_facade_qualified_names_resolve_to_operations(operation: str) -> None:
    assert callable(getattr(api, operation))


@pytest.mark.parametrize(
    "source",
    [
        "import odfa11y as surface\nvalue = surface._batch\n",
        "import odfa11y as surface\nother = surface\nvalue = other._batch\n",
        "import odfa11y as surface\nimport math as local\nlocal = surface\nvalue = local._batch\n",
        "lazy from ... import _batch as private\n",
        'from importlib import import_module as load\nload("odfa11y.odf")\n',
        'from importlib import __import__ as load\nload("odfa11y.odf")\n',
        'import importlib as lib\nloader = getattr(lib, "import_module")\n',
        'import importlib as loading\nother = loading\nother.import_module("odfa11y.odf")\n',
        'import odfa11y as surface\ngetattr(surface, "_batch")\n',
        '__import__("odfa11y.odf")\n',
    ],
)
def test_cli_surface_checks_static_paths_tach_can_miss(tmp_path, source: str) -> None:
    path = tmp_path / "probe.py"
    path.write_text(source)
    with pytest.raises(BoundaryError):
        _check_presentation(path, "odfa11y.cli.nested", "odfa11y", {"batch"})


@pytest.mark.parametrize(
    "source",
    [
        (
            "import odfa11y as api\noperation = api.run\n"
            "def real_part(api: int) -> int:\n    return api.real\n"
        ),
        "import odfa11y as api\noperation = lambda api: api.real\nother = api.run\n",
        "import odfa11y as api\ndef load(api=api.run):\n    return api\n",
        "lazy from ... import run as operation\n",
    ],
)
def test_facade_binding_allows_public_members_and_unrelated_parameter_scopes(
    tmp_path, source: str
) -> None:
    path = tmp_path / "probe.py"
    path.write_text(source)
    _check_presentation(path, "odfa11y.cli.nested", "odfa11y", {"run"})


@pytest.mark.parametrize(
    "source",
    [
        "import odfa11y as api\napi = 1\n",
        "import odfa11y as api\ndef bad():\n    global api\n    return api.run\n",
        "import odfa11y as api\ndef bad():\n    return api._batch\n",
        "import odfa11y as api\napi.run = None\n",
        "def bad():\n    import odfa11y as api\n    return api.run\n",
        "import odfa11y as api\ndef bad():\n    return api\n",
        "import odfa11y as api\nimport math as api\n",
        "import odfa11y as api\ndef bad(x=api._batch):\n    return x\n",
    ],
)
def test_facade_module_binding_cannot_be_captured_or_changed(tmp_path, source: str) -> None:
    path = tmp_path / "probe.py"
    path.write_text(source)
    with pytest.raises(BoundaryError):
        _check_presentation(path, "odfa11y.cli", "odfa11y", {"run"})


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
