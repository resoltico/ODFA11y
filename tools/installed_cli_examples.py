# SPDX-License-Identifier: AGPL-3.0-only
"""Qualify the installed console script and module outside the checkout."""

import json
import os
import subprocess
import sys
from functools import cache
from hashlib import sha256
from importlib.metadata import distribution
from importlib.resources import files
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator
from referencing import Registry, Resource

from odfa11y import api

EXECUTABLE = Path(sys.executable).with_name("odfa11y.exe" if os.name == "nt" else "odfa11y")
CLI_CONTRACT = "odfa11y-cli/4"
DISCOVERY_VERSION = 1
ENVELOPE_VERSION = 3
BATCH_RESULT_VERSION = 4
BATCH_SUMMARY_VERSION = 4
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
def _schema(name: str) -> Validator:
    documents = {}
    registry = Registry()
    schemas = files("odfa11y").joinpath("schemas")
    for path in schemas.iterdir():
        if path.name.endswith(".schema.json"):
            document = json.loads(path.read_text(encoding="utf-8"))
            documents[document["$id"]] = document
            registry = registry.with_resource(document["$id"], Resource.from_contents(document))
    return Draft202012Validator(documents[f"urn:odfa11y:schema:{name}"], registry=registry)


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
    discovery = kind == "version"
    _schema("cli-version" if discovery else "cli").validate(payload)
    _require(payload["kind"] == kind, payload)
    expected_version = DISCOVERY_VERSION if discovery else ENVELOPE_VERSION
    _require(payload["schema_version"] == expected_version, payload)
    return payload


def _check_machine_help() -> None:
    leaves = {
        "audit",
        "plan create",
        "plan check",
        "plan diff",
        "plan format",
        "remediate preview",
        "remediate publish",
        "export",
        "compare",
        "run",
        "batch run",
        "batch preview",
        "batch generate-plans",
        "evidence verify",
        "evidence prepare-review",
        "evidence finalize-review",
        "evidence prepare-attachment",
        "example copy",
        "doctor",
        "config show",
        "explain",
    }
    raw = {
        "audit": "raw-sarif",
        "compare": "raw-sarif",
        "plan create": "raw-toml",
        "plan format": "raw-toml",
    }
    for leaf in sorted(leaves):
        path = leaf.split()
        record = _envelope(_invoke("--json", "--", *path, "--help"), code=0, kind="help")
        descriptor = record["descriptor"]
        _require(descriptor["path"] == path and descriptor["commands"] == [], descriptor)
        _require(
            set(descriptor["outputs"]) == {"text", "json", *([raw[leaf]] if leaf in raw else [])},
            descriptor,
        )
        _require(
            descriptor["result_schema"] == "urn:odfa11y:schema:cli#/$defs/result-" + "-".join(path),
            descriptor,
        )
        if leaf == "evidence finalize-review":
            operands = [item["id"] for item in descriptor["arguments"] if not item["flags"]]
            _require(operands == ["directory", "draft"], operands)


def _check_batch(source: str) -> None:
    Path("batch.toml").write_text(
        'schema_version = 2\ncontract = "serial-journal-1"\n\n[[documents]]\n'
        'id = "guide"\nsource = '
        + json.dumps(source, ensure_ascii=False)
        + '\nplan = "reviewed.toml"\n',
        encoding="utf-8",
    )
    _envelope(_invoke("--json", "batch", "preview", "batch.toml"), code=0, kind="result")
    _envelope(
        _invoke(
            "--json",
            "batch",
            "generate-plans",
            "batch.toml",
            "--output-dir",
            "plans",
            "--config",
            "missing.toml",
        ),
        code=4,
        kind="invocation-error",
    )
    _require(not Path("plans").exists(), "Invalid batch generation published output.")
    _envelope(
        _invoke("--json", "batch", "generate-plans", "batch.toml", "--output-dir", "plans"),
        code=0,
        kind="result",
    )
    _require((Path("plans") / "guide.toml").is_file(), "Batch generation produced no plan.")

    result = _envelope(
        _invoke(
            "--json",
            "batch",
            "run",
            "batch.toml",
            "--profile",
            "source",
            "--output-dir",
            "batch-evidence",
        ),
        code=0,
        kind="result",
    )
    live = result["payload"]
    root = Path("batch-evidence")
    summary = json.loads((root / "batch.json").read_bytes())
    identity = json.loads((root / ".journal" / "batch.json").read_bytes())
    journal_sha256 = sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()
    _schema("batch").validate(summary)
    _require(live["schema_version"] == BATCH_RESULT_VERSION, live)
    _require(summary["schema_version"] == BATCH_SUMMARY_VERSION, summary)
    _require(summary["journal_sha256"] == journal_sha256, summary)
    _require(live["unmeasured_ids"] == [] and live["cleanup_failure"] is None, live)
    _require(live["items"] == summary["items"], result)
    resumed = api.batch("batch.toml", root, profile=api.Profile.SOURCE, resume=True)
    checkpoint = resumed.summary
    _require(
        isinstance(checkpoint, api.BatchSummary) and checkpoint.as_dict() == summary,
        resumed.as_dict(),
    )


def _check_native_target_policy() -> None:
    config = _envelope(
        _invoke("--json", "config", "show", "--profile", "pdf", "--pdf-target", "ua2"),
        code=0,
        kind="result",
    )
    choice = config["payload"]["applicability"]["pdf_target"]
    _require(choice["state"] == "unqualified", choice)
    _require(choice["reason_code"] == "native-pdf-target-requires-production", choice)
    help_record = _envelope(_invoke("--json", "run", "--help"), code=0, kind="help")
    option = next(
        item for item in help_record["descriptor"]["arguments"] if item["id"] == "pdf_target"
    )
    _require(option["choices"] == ["ua1", "ua2"], option)
    _require(option["profile_constraints"]["pdf"]["ua2"] == choice, option)
    refused = _envelope(
        _invoke(
            "--json",
            "run",
            "missing.odt",
            "--plan",
            "missing.toml",
            "--output-dir",
            "unused-output",
            "--profile",
            "pdf",
            "--pdf-target",
            "ua2",
        ),
        code=4,
        kind="invocation-error",
    )
    _require(refused["failure"]["code"] == choice["reason_code"], refused)
    _require(not Path("unused-output").exists(), "The unqualified run published output.")


def main() -> None:
    version = _invoke("--json", "--version")
    module = _invoke("--json", "--version", module=True)
    _envelope(module, code=0, kind="version")
    _require(
        version.stdout == module.stdout, "Module and console-script version responses disagree."
    )
    value = _envelope(version, code=0, kind="version")
    _require(value["cli_contract"] == CLI_CONTRACT, value)
    _require(value["capabilities"]["batch"] == "batch-result/4", value)
    _require(value["capabilities"]["audit"] == "audit-result/4", value)
    _require(value["capabilities"]["sarif"] == "sarif-stdout/2", value)
    _require(value["version"] == distribution("odfa11y").version, value)
    _envelope(_invoke("--json", "evidence", "unlisted", "--help"), code=4, kind="invocation-error")
    _check_machine_help()
    _check_native_target_policy()
    for tokens in (
        ("batch", "batch.toml", "--dry-run"),
        ("remediate", "original.fodt", "candidate.fodt", "--dry-run"),
    ):
        _envelope(_invoke("--json", *tokens), code=4, kind="invocation-error")

    # The source name deliberately mixes whitespace, an apostrophe and non-ASCII text.
    source = "Garden's orientation 日.fodt"
    _envelope(_invoke("--json", "example", "copy", source), code=0, kind="result")
    original = Path(source).read_bytes()
    audited = _invoke(
        "--json",
        "audit",
        "--schema",
        "--pdf-target",
        "ua1",
        "--verapdf",
        "missing-verapdf",
        "--",
        source,
    )
    result = _envelope(audited, code=FINDINGS, kind="result")
    _require(result["command"] == "audit" and result["outcome_kind"] == "errors", result)
    _require(isinstance(result["publications"], dict), result)
    item = result["payload"]["inputs"][0]
    _require(item["source_name"] == source and "outcome_kind" not in result["payload"], result)
    _require(
        {check["check"]: check["state"] for check in item["observations"]}
        == {"odf-schema": "completed", "pdf-validation": "inapplicable"},
        item,
    )

    named = _invoke("--json", "plan", "create", "--output", "plan.toml", "--", source)
    _envelope(named, code=0, kind="result")
    raw = _invoke("plan", "create", "--output", "-", "--", source)
    _require(raw.returncode == 0 and not raw.stderr, raw)
    _require(raw.stdout == Path("plan.toml").read_bytes(), "Raw and named plans differ.")
    literal = _invoke("plan", "create", "--output", "./-", "--", source)
    _require(literal.returncode == 0 and Path("-").read_bytes() == raw.stdout, literal)
    reviewed = raw.stdout.replace(
        b"unanswered = true", 'title = "Garden volunteer orientation 日"'.encode()
    )
    _require(reviewed != raw.stdout, "Expected the sample metadata question.")
    Path("reviewed.toml").write_bytes(reviewed)
    _check_batch(source)

    log = _invoke("audit", "--strict", "--sarif", "-", "--source-root", ".", "--", source)
    _require(log.returncode == FINDINGS and not log.stderr, log)
    sarif = json.loads(log.stdout)
    _require([finding["ruleId"] for finding in sarif["runs"][0]["results"]] == ["META001"], sarif)
    _require(
        sarif["runs"][0]["invocations"] == [{"executionSuccessful": True, "exitCode": 2}], sarif
    )
    named_sarif = _invoke(
        "audit",
        "--strict",
        "--sarif",
        "finding.sarif",
        "--source-root",
        ".",
        "--width",
        "30",
        "--rule",
        "META001",
        "--",
        source,
    )
    _require(named_sarif.returncode == FINDINGS and b"META001" in named_sarif.stdout, named_sarif)
    _require(Path("finding.sarif").read_bytes() == log.stdout, named_sarif)

    _envelope(
        _invoke("--json", "remediate", "preview", source, "--plan", "reviewed.toml"),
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
