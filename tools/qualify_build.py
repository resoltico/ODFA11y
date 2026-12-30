# SPDX-License-Identifier: AGPL-3.0-only
"""Rebuild distributions and verify an installed wheel outside the checkout."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

from tools.build_distributions import build
from tools.release_artifacts import ReleaseArtifacts, capture_distributions, distribution_pair
from tools.source_inventory import read_resolved_source

ROOT = Path(__file__).resolve().parents[1]
CLI_SMOKE = "tools/installed_cli_examples.py"
SMOKE = """import hashlib
import importlib.metadata
import json
import os
import runpy
import sys
from pathlib import Path
import odfa11y
import odfa11y.odf as odf
from odfa11y import api

os.environ["PATH"] = ""
expected = json.loads(Path(sys.argv[1]).read_text())
package = importlib.metadata.distribution(expected["name"])
assert Path(odfa11y.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert package.version == expected["version"] == odfa11y.__version__
assert package.metadata["Requires-Python"] == expected["requires-python"]
assert package.metadata["License-Expression"] == expected["license"]
assert any(str(name).endswith("odfa11y/py.typed") for name in package.files)
for name, details in odf.provenance().items():
    path = package.locate_file("odfa11y/odf/schemas/" + name)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == details["sha256"]
source = Path("first-run.fodt")
source.write_bytes(package.locate_file("odfa11y/examples/first-run.fodt").read_bytes())
original = source.read_bytes()
examples = runpy.run_path(str(Path("core_examples.py").resolve()))
reports = examples["inspect_source"](source.resolve(), Path("api-example").resolve())
assert len(reports) == 2
assert all([finding.rule_id for finding in report.findings] == ["META001"] for report in reports)
work = Path("work")
work.mkdir()
plan_path = work / "plan.toml"
prepared = api.plan(source, output=api.FileTarget(plan_path))
assert prepared.representation.output.published
template = plan_path.read_text(encoding="utf-8")
assert template.count("unanswered = true") == 1
reviewed = work / "reviewed.toml"
reviewed.write_text(
    template.replace("unanswered = true", 'title = "Garden volunteer orientation"'),
    encoding="utf-8",
)
checked = api.check_plan(source, reviewed)
assert checked.answered == 1 and checked.unanswered == 0
destination = work / "reviewed.fodt"
preview = api.preview_remediation(source, reviewed)
assert preview.outcome_kind == api.OutcomeKind.PASSED and not destination.exists()
edited = api.publish_remediation(source, reviewed, output=api.FileTarget(destination))
assert edited.published
assert source.read_bytes() == original
before = odf.OdfDocument.open(source)
after = odf.OdfDocument.open("work/reviewed.fodt")
assert odf.validate(before).count == odf.validate(after).count == 0
assert not api.audit("work/reviewed.fodt").reports[0].findings
import base64
import io
from PIL import Image
from lxml import etree

before_xml = etree.fromstring(original)
after_xml = etree.parse("work/reviewed.fodt").getroot()
for expression in ("//office:binary-data/text()", "//dc:description/text()"):
    expected_value, = before_xml.xpath(expression, namespaces=odf.NS)
    actual_value, = after_xml.xpath(expression, namespaces=odf.NS)
    assert expected_value == actual_value
asset, = after_xml.xpath("//office:binary-data/text()", namespaces=odf.NS)
with Image.open(io.BytesIO(base64.b64decode(asset))) as image:
    assert image.size == (6, 6)
    image.verify()
title, = after_xml.xpath("//dc:title/text()", namespaces=odf.NS)
assert title == "Garden volunteer orientation"
assert not before_xml.xpath("//dc:title", namespaces=odf.NS)
bundle = api.run(
    source, Path("work/reviewed.toml"), Path("evidence"), profile=api.Profile.SOURCE
)
assert bundle.outcome_kind == api.OutcomeKind.PASSED
integrity = api.verify_evidence("evidence")
assert integrity.outcome_kind == api.OutcomeKind.PASSED, integrity
assert not any(name == "odfa11y.cli" or name.startswith("odfa11y.cli.") for name in sys.modules)
print("Installed-wheel provenance and public examples passed.")
"""


def _run(arguments: list[str], cwd: Path) -> None:
    subprocess.run(arguments, cwd=cwd, check=True, stdout=sys.stderr)  # noqa: S603  Fixed qualification commands, no shell.


def _require_reproducible(expected: dict[str, str], actual: dict[str, str]) -> None:
    if actual != expected:
        message = "Distributions rebuilt from the source archive differ byte-for-byte"
        raise ValueError(message)


def qualification_inputs(root: Path, manifest: bytes) -> dict[str, bytes]:
    """Capture the resolved inputs used by the independent rebuild and wheel smoke."""
    return {
        "pyproject.toml": manifest,
        "uv.lock": read_resolved_source(root, "uv.lock"),
        "tools/core_examples.py": read_resolved_source(root, "tools/core_examples.py"),
        CLI_SMOKE: read_resolved_source(root, CLI_SMOKE),
    }


def _verify_rebuild(artifacts: ReleaseArtifacts, work: Path) -> None:
    source_root = work / "source"
    source_root.mkdir()
    with tarfile.open(artifacts.archive.path) as source_archive:
        source_archive.extractall(source_root, filter="data")
    rebuild = work / "rebuilt"
    build(next(source_root.iterdir()), rebuild)
    actual = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for pattern in ("*.whl", "*.tar.gz")
        for path in rebuild.glob(pattern)
    }
    _require_reproducible(artifacts.digests, actual)


def qualify(
    artifacts: ReleaseArtifacts,
    *,
    project: dict,
    inputs: dict[str, bytes],
    installed_only: bool = False,
) -> None:
    work = Path(tempfile.mkdtemp(prefix="odfa11y-qualification-"))
    try:
        if not installed_only:
            _verify_rebuild(artifacts, work)
        environment = work / "wheel-env"
        _run(["uv", "venv", "--python", sys.executable, str(environment)], work)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        requirements = work / "runtime-requirements.txt"
        locked = work / "locked-project"
        locked.mkdir()
        for name in ("pyproject.toml", "uv.lock"):
            (locked / name).write_bytes(inputs[name])
        _run(
            [
                "uv",
                "export",
                "--locked",
                "--no-dev",
                "--no-emit-project",
                "--output-file",
                str(requirements),
            ],
            locked,
        )
        _run(
            ["uv", "pip", "sync", "--python", str(python), "--require-hashes", str(requirements)],
            work,
        )
        _run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                str(python),
                "--no-deps",
                str(artifacts.wheel.path),
            ],
            work,
        )
        smoke = work / "installed"
        smoke.mkdir()
        (smoke / "core_examples.py").write_bytes(inputs["tools/core_examples.py"])
        (smoke / "expected.json").write_text(json.dumps(project))
        (smoke / "smoke.py").write_text(SMOKE)
        _run([str(python), "-I", str(smoke / "smoke.py"), str(smoke / "expected.json")], smoke)
        cli_smoke = work / "cli"
        cli_smoke.mkdir()
        script = cli_smoke / Path(CLI_SMOKE).name
        script.write_bytes(inputs[CLI_SMOKE])
        _run([str(python), "-I", str(script)], cli_smoke)
    except BaseException:
        sys.stderr.write(f"Qualification evidence retained at {work}\n")
        raise
    else:
        shutil.rmtree(work)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--installed-only",
        action="store_true",
        help="Exercise the installed wheel of an already qualified distribution pair.",
    )
    args = parser.parse_args()
    manifest = read_resolved_source(ROOT, "pyproject.toml")
    project = tomllib.loads(manifest.decode("utf-8"))["project"]
    inputs = qualification_inputs(ROOT, manifest)
    with capture_distributions(*distribution_pair(args.directory)) as artifacts:
        qualify(artifacts, project=project, inputs=inputs, installed_only=args.installed_only)
        artifacts.require_originals()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
