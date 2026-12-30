# SPDX-License-Identifier: AGPL-3.0-only
"""Check production coverage and static facade access outside Tach's import model."""

import ast
import io
import re
import subprocess
import symtable
import sys
import tokenize
import tomllib
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path, PurePosixPath

from tools.source_inventory import production_stub_error


class BoundaryError(ValueError):
    """The checkout does not meet the production boundary policy."""


def check_source(root: Path) -> Path:
    """Check scope, public declarations and statically visible presentation imports."""
    config = tomllib.loads((root / "tach.toml").read_text(encoding="utf-8"))
    facade = _check_minimum_policy(config)
    package_name, _, _ = facade.rpartition(".")
    owners = _owners(config["modules"])
    presentation = _check_presentation_policy(config["modules"], package_name)
    _check_review_sheet_policy(config["modules"], package_name)
    source_root = root / config["source_roots"][0]
    package = source_root / package_name
    exports = _check_interfaces(source_root, config, facade, package_name)
    for path, owner in _checked_sources(source_root, package, owners, package_name):
        if owner in presentation:
            module = ".".join(path.parent.relative_to(source_root).parts)
            _check_presentation(path, module, facade, exports)
    return package.relative_to(root)


MINIMUM_SETTINGS = {
    "source_roots": ["src"],
    "exclude": ["**/__pycache__"],
    "respect_gitignore": False,
    "root_module": "forbid",
    "exact": True,
    "layers_explicit_depends_on": True,
    "forbid_circular_dependencies": True,
    "ignore_type_checking_imports": False,
}
REQUIRED_ERROR_RULES = (
    "unused_ignore_directives",
    "require_ignore_directive_reasons",
    "unused_external_dependencies",
)


def _check_minimum_policy(config: dict) -> str:
    for key, expected in MINIMUM_SETTINGS.items():
        value = config.get(key)
        if type(value) is not type(expected) or value != expected:
            message = f"The production boundary policy requires {key} = {expected!r}."
            raise BoundaryError(message)
    rules = config.get("rules", {})
    for rule in REQUIRED_ERROR_RULES:
        if rules.get(rule) != "error":
            message = f"The production boundary policy requires {rule} = 'error'."
            raise BoundaryError(message)
    if config.get("layers", [])[:3] != [
        "presentation",
        {"name": "facade", "closed": True},
        "application",
    ]:
        message = (
            "The boundary policy requires a closed facade between presentation and application."
        )
        raise BoundaryError(message)
    layers = {item["path"]: item["layer"] for item in config["modules"]}
    facades = [name for name, layer in layers.items() if layer == "facade"]
    if len(facades) != 1 or facades[0].split(".")[1:] != ["api"]:
        message = "Only the explicit package API may own the closed facade."
        raise BoundaryError(message)
    external = config.get("external", {})
    if external.get("exclude") or external.get("rename"):
        message = "External dependency exclusions and import renames require an approved policy."
        raise BoundaryError(message)
    return facades[0]


def _check_presentation_policy(modules: list[dict], package: str) -> set[str]:
    cli = f"{package}.cli"
    roles = {cli: ([f"{package}.api"], ["wcwidth"]), f"{package}.__main__": ([cli], [])}
    declared = {item["path"]: item for item in modules}
    if declared.get(package, {}).get("depends_on") != [f"{package}.version"]:
        message = "The package initializer may depend only on package metadata."
        raise BoundaryError(message)
    if {name for name, item in declared.items() if item["layer"] == "presentation"} != roles.keys():
        message = "Presentation must consist of the CLI package and the standalone entry point."
        raise BoundaryError(message)
    prefixes = tuple(f"{name}." for name in roles)
    nested = sorted(name for name in declared if name.startswith(prefixes))
    if nested:
        message = f"The presentation owners cannot be subdivided: {', '.join(nested)}."
        raise BoundaryError(message)
    for name, (internal, external) in roles.items():
        item = declared[name]
        if item.get("depends_on") != internal or item.get("depends_on_external") != external:
            message = (
                f"{name} requires presentation dependencies {internal} "
                f"and external imports {external}."
            )
            raise BoundaryError(message)
    return set(roles)


def _owners(modules: list[dict]) -> set[str]:
    owners = {item["path"] for item in modules}
    if len(owners) != len(modules):
        message = "Tach module owners must be unique."
        raise BoundaryError(message)
    for item in modules:
        name = item["path"]
        dependencies = item.get("depends_on")
        if not isinstance(dependencies, list):
            message = (
                f"{name} requires an explicit depends_on list, including [] for no dependencies."
            )
            raise BoundaryError(message)
        if item.get("utility") or item.get("unchecked"):
            message = f"{name} cannot bypass production boundary checks."
            raise BoundaryError(message)
        if len(set(dependencies)) != len(dependencies) or not set(dependencies) <= owners:
            message = f"{name} requires unique literal dependency owners."
            raise BoundaryError(message)
    return owners


def _check_review_sheet_policy(modules: list[dict], facade: str) -> None:
    sheet = f"{facade}.evidence.review_sheet"
    owner = next((item for item in modules if item["path"] == sheet), None)
    if owner is None or owner.get("visibility") != [f"{facade}.application"]:
        message = "Only application composition may depend on the offline review sheet."
        raise BoundaryError(message)


def _checked_sources(
    source_root: Path, package: Path, owners: set[str], package_name: str
) -> Iterator[tuple[Path, str]]:
    for path in sorted(source_root.rglob("*")):
        relative = path.relative_to(source_root)
        if "__pycache__" in relative.parts:
            continue
        if path.name == "tach.domain.toml":
            message = f"Production policy belongs in tach.toml. Remove {relative}."
            raise BoundaryError(message)
        if path.suffix not in {".py", ".pyi"}:
            continue
        if problem := production_stub_error(PurePosixPath(relative.as_posix())):
            raise BoundaryError(problem)
        if not path.is_relative_to(package):
            message = f"Production source {relative} is outside the product package."
            raise BoundaryError(message)
        parts = relative.with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        owner = next(
            (name for i in range(len(parts), 0, -1) if (name := ".".join(parts[:i])) in owners),
            None,
        )
        if owner is None or (owner == package_name and path != package / "__init__.py"):
            message = (
                f"Production source {relative} requires an owner outside the package initializer."
            )
            raise BoundaryError(message)
        _check_suppressions(path, relative)
        yield path, owner


def _check_suppressions(path: Path, relative: Path) -> None:
    tokens = tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline)
    for token in tokens:
        if token.type == tokenize.COMMENT and token.string[1:].lstrip().startswith("tach-ignore"):
            message = f"{relative}:{token.start[0]} requires review before suppressing Tach."
            raise BoundaryError(message)


def _declared_exports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    values = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets)
    ]
    if len(values) != 1:
        message = f"{path} requires one literal __all__ declaration."
        raise BoundaryError(message)
    names = ast.literal_eval(values[0])
    if not isinstance(names, list | tuple) or not all(
        isinstance(name, str) and name.isidentifier() for name in names
    ):
        message = f"{path} requires literal export names."
        raise BoundaryError(message)
    if len(set(names)) != len(names):
        message = f"{path} exports a name more than once."
        raise BoundaryError(message)
    return set(names)


def _check_interfaces(source_root: Path, config: dict, facade: str, package: str) -> set[str]:
    interfaces = {}
    for entry in config["interfaces"]:
        [pattern] = entry["from"]
        owner = pattern.replace(r"\.", ".")
        if (
            not all(part.isidentifier() for part in owner.split("."))
            or re.escape(owner) != pattern
            or owner in interfaces
        ):
            message = f"{pattern} must identify exactly one named interface owner."
            raise BoundaryError(message)
        base = source_root.joinpath(*owner.split("."))
        path = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
        exports = _declared_exports(path)
        if exports != set(entry["expose"]) or len(exports) != len(entry["expose"]):
            message = f"Tach interface for {owner} differs from its __all__."
            raise BoundaryError(message)
        interfaces[owner] = exports
    expected = {facade, f"{package}.plans", f"{package}.evidence.review_sheet"} | {
        item["path"]
        for item in config["modules"]
        if item["layer"] == "families"
        and source_root.joinpath(*item["path"].split("."), "__init__.py").is_file()
    }
    if not expected <= interfaces.keys():
        message = f"Missing named interfaces for {', '.join(sorted(expected - interfaces.keys()))}."
        raise BoundaryError(message)
    return interfaces[facade]


DYNAMIC_IMPORTS = {
    ("importlib", "import_module"),
    ("importlib", "__import__"),
    ("builtins", "__import__"),
}


def _check_presentation(path: Path, module: str, facade: str, exports: set[str]) -> None:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    watched = _checked_imports(tree, path, module, facade, exports)
    if watched:
        symbols = symtable.symtable(source, str(path), "exec")
        _check_binding_scope(symbols, watched, path, module_scope=True)
    _QualifiedAccess(path, watched, facade, exports).visit(tree)


def _checked_imports(
    tree: ast.Module, path: Path, module: str, facade: str, exports: set[str]
) -> dict[str, str]:
    watched = {}
    local_names = []
    top_level = set(tree.body)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        for local, owner in _import_bindings(node, path, module, facade, exports):
            local_names.append(local)
            if owner in {facade, "importlib", "builtins"}:
                if node not in top_level or local in watched:
                    message = f"{path}:{node.lineno} requires one module-level binding for {owner}."
                    raise BoundaryError(message)
                watched[local] = owner
    if sum(owner == facade for owner in watched.values()) > 1 or any(
        local_names.count(name) != 1 for name in watched
    ):
        message = f"{path} requires distinct module bindings and a single qualified facade binding."
        raise BoundaryError(message)
    return watched


def _import_bindings(
    node: ast.Import | ast.ImportFrom, path: Path, module: str, facade: str, exports: set[str]
) -> Iterator[tuple[str, str]]:
    if isinstance(node, ast.Import):
        for name in node.names:
            if name.name == facade and name.asname is None:
                message = f"{path}:{node.lineno} must bind the qualified facade explicitly."
                raise BoundaryError(message)
            root = name.name.partition(".")[0]
            yield (name.asname, name.name) if name.asname else (root, root)
        return
    owner = resolve_name("." * node.level + (node.module or ""), module)
    for name in node.names:
        if owner == facade and name.name not in exports:
            message = f"{path}:{node.lineno} requests unexported facade name {name.name!r}."
            raise BoundaryError(message)
        if (owner, name.name) in DYNAMIC_IMPORTS:
            message = f"{path}:{node.lineno} imports a dynamic import entry point."
            raise BoundaryError(message)
        yield name.asname or name.name, f"{owner}.{name.name}"


def _check_binding_scope(
    table: symtable.SymbolTable, watched: dict[str, str], path: Path, *, module_scope: bool = False
) -> None:
    for symbol in table.get_symbols():
        name = symbol.get_name()
        if name not in watched:
            continue
        if module_scope:
            rebinds = symbol.is_assigned() or symbol.is_declared_global()
        else:
            rebinds = (
                (symbol.is_local() and not symbol.is_parameter())
                or symbol.is_declared_global()
                or symbol.is_nonlocal()
            )
        if rebinds:
            line = max(1, table.get_lineno())
            message = f"{path}:{line} cannot rebind the reserved module name {name!r}."
            raise BoundaryError(message)
    for child in table.get_children():
        _check_binding_scope(child, watched, path)


class _QualifiedAccess(ast.NodeVisitor):
    """Check direct member access without following assignments or arbitrary values."""

    def __init__(self, path: Path, watched: dict[str, str], facade: str, exports: set[str]) -> None:
        self.path = path
        self.watched = watched
        self.facade = facade
        self.exports = exports

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "__import__" and isinstance(node.ctx, ast.Load):
            message = f"{self.path}:{node.lineno} uses a dynamic import entry point."
            raise BoundaryError(message)
        if node.id in self.watched:
            message = f"{self.path}:{node.lineno} must access {node.id!r} directly by member."
            raise BoundaryError(message)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        owner = self.watched.get(node.value.id) if isinstance(node.value, ast.Name) else None
        if owner is None:
            self.generic_visit(node)
            return
        if not isinstance(node.ctx, ast.Load):
            message = f"{self.path}:{node.lineno} cannot change a qualified module member."
            raise BoundaryError(message)
        if owner == self.facade and node.attr not in self.exports:
            message = f"{self.path}:{node.lineno} requests unexported facade name {node.attr!r}."
            raise BoundaryError(message)
        if (owner, node.attr) in DYNAMIC_IMPORTS:
            message = f"{self.path}:{node.lineno} uses a dynamic import entry point."
            raise BoundaryError(message)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> None:
        args = node.args
        parameters = {
            arg.arg
            for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
            if arg is not None
        }
        watched = self.watched
        local = {name: owner for name, owner in watched.items() if name not in parameters}
        for field, value in ast.iter_fields(node):
            # Defaults, annotations and decorators are outside the parameter scope.
            self.watched = local if field == "body" else watched
            for child in value if isinstance(value, list) else (value,):
                if isinstance(child, ast.AST):
                    self.visit(child)
        self.watched = watched

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function
    visit_Lambda = _visit_function


def check_external_observations(root: Path, package: Path) -> None:
    """Exercise the locked external scanner when there are runtime requirements."""
    manifest = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    if not manifest["project"].get("dependencies"):
        return
    result = subprocess.run(  # noqa: S603 Locked Tach and a repository source path.
        [sys.executable, "-m", "tach", "report", str(package), "--external", "--raw"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        message = result.stderr.strip() or "Tach could not report external imports."
        raise BoundaryError(message)
    header, _, entries = result.stdout.strip().partition("\n")
    if header != "# External Dependencies" or not entries.strip():
        message = "Tach observed no third-party imports despite declared runtime dependencies."
        raise BoundaryError(message)
    sys.stdout.write("Tach observed runtime imports: " + ", ".join(entries.splitlines()) + "\n")


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    try:
        package = check_source(root)
        check_external_observations(root, package)
    except (BoundaryError, OSError, SyntaxError, ImportError) as error:
        sys.stderr.write(f"Architecture: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
