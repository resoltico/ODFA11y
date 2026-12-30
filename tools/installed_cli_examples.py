# SPDX-License-Identifier: AGPL-3.0-only
"""Qualify the installed console script and module outside the checkout."""

import json
import os
import subprocess
import sys
from functools import cache
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator
from referencing import Registry, Resource

EXECUTABLE = Path(sys.executable).with_name("odfa11y.exe" if os.name == "nt" else "odfa11y")
CLI_CONTRACT = "odfa11y-cli/1"
FINDINGS = 2


def _invoke(*arguments: str, module: bool = False) -> subprocess.CompletedProcess[bytes]:
    entrypoint = [sys.executable, "-I", "-m", "odfa11y"] if module else [str(EXECUTABLE)]
    return subprocess.run(  # noqa: S603  Execute the qualified wheel's two installed entrypoints.
        [*entrypoint, *arguments],
        env={**os.environ, "PYTHONIOENCODING": "ascii", "NO_COLOR": "1"},
        check=False,
        capture_output=True,
        timeout=120,
    )


@cache
def _schema() -> Validator:
    documents = {}
    registry = Registry()
    schemas = files("odfa11y").joinpath("schemas")
    for path in schemas.iterdir():
        if path.name.endswith(".schema.json"):
            document = json.loads(path.read_text(encoding="utf-8"))
            documents[document["$id"]] = document
            registry = registry.with_resource(document["$id"], Resource.from_contents(document))
    return Draft202012Validator(documents["urn:odfa11y:schema:cli"], registry=registry)


def _require(condition: bool, detail: object) -> None:
    if not condition:
        message = f"Installed CLI qualification failed. {detail}"
        raise ValueError(message)


def _envelope(result: subprocess.CompletedProcess[bytes], *, code: int, kind: str) -> dict:
    _require(result.returncode == code, result)
    _require(not result.stderr, result.stderr)
    _require(
        result.stdout.endswith(b"\n") and not result.stdout.endswith(b"\r\n"),
        "Expected UTF-8 envelope with LF.",
    )
    payload = json.loads(result.stdout.decode("utf-8", errors="strict"))
    _schema().validate(payload)
    _require(payload["kind"] == kind, payload)
    _require(payload["schema_version"] == 1, payload)
    return payload


def main() -> None:
    version = _invoke("--json", "--version")
    module = _invoke("--json", "--version", module=True)
    _envelope(module, code=0, kind="version")
    _require(
        version.stdout == module.stdout, "Module and console-script version responses disagree."
    )
    value = _envelope(version, code=0, kind="version")
    _require(value["cli_contract"] == CLI_CONTRACT, value)
    _require(value["version"] == distribution("odfa11y").version, value)
    _envelope(_invoke("--json", "evidence", "unlisted", "--help"), code=4, kind="invocation-error")

    # The source name deliberately mixes whitespace, an apostrophe and non-ASCII text.
    source = "Garden's orientation 日.fodt"
    _envelope(_invoke("--json", "example", "copy", source), code=0, kind="result")
    original = Path(source).read_bytes()
    audited = _invoke("--json", "audit", "--schema", "--", source)
    result = _envelope(audited, code=FINDINGS, kind="result")
    _require(result["command"] == "audit" and result["outcome_kind"] == "errors", result)
    _require(result["payload"]["inputs"][0]["source_name"] == source, result)

    named = _invoke("--json", "plan", "create", "--output", "plan.toml", "--", source)
    _envelope(named, code=0, kind="result")
    raw = _invoke("plan", "create", "--output", "-", "--", source)
    _require(raw.returncode == 0 and not raw.stderr, raw)
    _require(raw.stdout == Path("plan.toml").read_bytes(), "Raw and named plans differ.")
    reviewed = raw.stdout.replace(
        b"unanswered = true", 'title = "Garden volunteer orientation 日"'.encode()
    )
    _require(reviewed != raw.stdout, "Expected the sample metadata question.")
    Path("reviewed.toml").write_bytes(reviewed)

    log = _invoke("audit", "--strict", "--sarif", "-", "--source-root", ".", "--", source)
    _require(log.returncode == FINDINGS and not log.stderr, log)
    sarif = json.loads(log.stdout)
    _require([finding["ruleId"] for finding in sarif["runs"][0]["results"]] == ["META001"], sarif)

    _envelope(
        _invoke(
            "--json", "remediate", source, "preview.fodt", "--plan", "reviewed.toml", "--dry-run"
        ),
        code=0,
        kind="result",
    )
    _require(not Path("preview.fodt").exists(), "Preview published a file.")
    _envelope(
        _invoke(
            "--json",
            "run",
            source,
            "--plan",
            "reviewed.toml",
            "--profile",
            "source",
            "--output-dir",
            "evidence",
        ),
        code=0,
        kind="result",
    )
    verified = _envelope(_invoke("--json", "evidence", "verify", "evidence"), code=0, kind="result")
    _require(verified["payload"]["integrity"] == "passed", verified)
    _require(verified["payload"]["disposition"] == "incomplete", verified)
    _require(Path(source).read_bytes() == original, "The captured source changed.")
    sys.stdout.write("Installed console script, module and offline CLI schema checks passed.\n")


if __name__ == "__main__":
    main()
