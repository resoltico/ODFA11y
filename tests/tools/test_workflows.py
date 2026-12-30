# SPDX-License-Identifier: AGPL-3.0-only
"""Supply-chain hygiene shared by every workflow."""

import json
import os
import re
import shutil
import subprocess
import textwrap
import tomllib
lazy from pathlib import Path

import pytest

from odfa11y.native.libreoffice import MINIMUM_LIBREOFFICE_VERSION
from tests.fixtures.paths import REPOSITORY

WORKFLOWS = sorted((REPOSITORY / ".github/workflows").glob("*.yml"))


def test_workflows_are_discovered() -> None:
    assert {path.name for path in WORKFLOWS} >= {"checks.yml", "audit.yml", "hypothesis.yml"}


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_every_action_is_pinned_to_a_commit(workflow: Path) -> None:
    references = re.findall(
        r"^\s+(?:- )?uses: (\S+)", workflow.read_text(encoding="utf-8"), re.MULTILINE
    )
    assert references
    assert [ref for ref in references if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref)] == []


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_default_token_permissions_are_read_only(workflow: Path) -> None:
    assert re.search(
        r"^permissions:(?: \{\}|\n  contents: read)\n",
        workflow.read_text(encoding="utf-8"),
        re.MULTILINE,
    )


def test_the_pinned_linux_runtime_meets_the_supported_minimum() -> None:
    workflow = next(path for path in WORKFLOWS if path.name == "checks.yml")
    pins = tomllib.loads((REPOSITORY / "tools/native_versions.toml").read_text())
    version = pins["libreoffice"]["version"]
    assert tuple(int(part) for part in version.split(".")) >= MINIMUM_LIBREOFFICE_VERSION
    readme = (workflow.parents[2] / "README.md").read_text()
    minimum = ".".join(str(part) for part in MINIMUM_LIBREOFFICE_VERSION)
    assert f"LibreOffice {minimum} or newer" in readme


@pytest.mark.parametrize(
    ("name", "producer", "artifact"),
    [
        ("pypi.yml", "verify", "verified-pypi-distributions"),
        ("ghcr.yml", "qualify", "qualified-oci-image"),
    ],
)
def test_registry_publication_uses_exact_successful_artifact_attempt(
    name: str, producer: str, artifact: str
) -> None:
    workflow = next(path for path in WORKFLOWS if path.name == name).read_text(encoding="utf-8")
    assert f"needs: {producer}" in workflow
    assert "artifact-id: ${{ steps.upload.outputs.artifact-id }}" in workflow
    assert f"name: {artifact}-attempt-${{{{ github.run_attempt }}}}" in workflow
    assert f"artifact-ids: ${{{{ needs.{producer}.outputs.artifact-id }}}}" in workflow
    assert '[[ "$ARTIFACT_ID" =~ ^[0-9]+$ ]]' in workflow


@pytest.fixture
def audit_workflow_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Run the actual reusable step with a Docker transport witness."""
    bash = shutil.which("bash")
    if os.name == "nt" or not bash or not shutil.which("jq"):
        pytest.skip("Offline GitHub workflow replay needs POSIX Bash and jq")
    workflow = (REPOSITORY / ".github/workflows/audit-document.yml").read_text(encoding="utf-8")
    script = workflow.split("        run: |\n", 1)[1].split("      - name:", 1)[0]
    workspace = tmp_path / "source"
    workspace.mkdir()
    (workspace / "audit input.fodt").touch()
    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    docker = tmp_path / "docker"
    docker.write_text(
        """#!/usr/bin/env bash
printf '%s\\0' "$@" >> "$TRACE"
if [[ "$1" == pull ]]; then exit 0; fi
if [[ "${*: -2}" == '--json --version' ]]; then
    cat "$VERSION"
    exit "$VERSION_EXIT"
fi
cat "$AUDIT_RESPONSE"
exit "$AUDIT_EXIT"
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    # macOS realpath lacks the GNU -e option used on ubuntu-latest.
    realpath = tmp_path / "realpath"
    realpath.write_text(
        '#!/usr/bin/env bash\n[[ -f "$3" ]] && cd -- "$(dirname -- "$3")" && '
        'printf "%s/%s\\n" "$(pwd -P)" "$(basename -- "$3")"\n',
        encoding="utf-8",
    )
    realpath.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    version = tmp_path / "version"
    response = tmp_path / "response"
    trace = tmp_path / "trace"
    image = "ghcr.io/resoltico/odfa11y@sha256:" + "a" * 64
    for name, value in {
        "AUDIT_IMAGE": image,
        "AUDIT_SOURCE": "audit input.fodt",
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(runner_temp),
        "TRACE": str(trace),
        "VERSION": str(version),
        "AUDIT_RESPONSE": str(response),
    }.items():
        monkeypatch.setenv(name, value)

    def invoke(
        reply, *, status=0, format="json", version_status=0, matching=True, version_record=None
    ):
        if version_record is None:
            version_record = {
                "schema_version": 1 if matching else 3,
                "kind": "version",
                "version": "0.9.0",
                "cli_contract": "odfa11y-cli/4" if matching else "odfa11y-cli/3",
                "capabilities": {
                    **(
                        {"sarif": "sarif-stdout/2"}
                        if format == "sarif"
                        else {"audit": "audit-result/4"}
                    ),
                    "future-feature": "future-result/999",
                },
            }
        version.write_text(json.dumps(version_record), encoding="utf-8")
        response.write_text(reply, encoding="utf-8")
        for name, value in {
            "AUDIT_EXIT": str(status),
            "AUDIT_FORMAT": format,
            "VERSION_EXIT": str(version_status),
        }.items():
            monkeypatch.setenv(name, value)
        result = subprocess.run(  # noqa: S603  Execute the checked-in workflow with synthetic inputs.
            [bash, "-e", "-o", "pipefail", "-c", textwrap.dedent(script)],
            capture_output=True,
            check=False,
        )
        args = trace.read_bytes().decode("utf-8").split("\0")[:-1]
        container = [
            "run",
            "--rm",
            "--platform",
            "linux/amd64",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw",  # noqa: S108  Docker mount syntax.
            "--tmpfs",
            "/work:rw,mode=1777",
            "--volume",
            str(workspace) + ":/source:ro",
            image,
        ]
        prefix = ["pull", "--platform", "linux/amd64", image, *container, "--json", "--version"]
        assert args[: len(prefix)] == prefix
        if matching and version_status == 0:
            route = (
                ["--json", "audit", "--schema"]
                if format == "json"
                else ["audit", "--schema", "--sarif", "-", "--source-root", "/source"]
            )
            assert args[len(prefix) :] == [*container, *route, "--", "/source/audit input.fodt"]
        else:
            assert args == prefix
        assert not list(runner_temp.glob("odfa11y-audit.????????"))
        return result, runner_temp / ("odfa11y-audit." + format)

    return invoke


def test_audit_workflow_refuses_an_old_image_before_auditing(audit_workflow_step) -> None:
    result, report = audit_workflow_step("", matching=False, version_status=0)
    assert result.returncode == 4
    assert b"ODFA11y CLI protocol mismatch" in result.stderr
    assert not report.exists()


@pytest.mark.parametrize(
    ("format", "capabilities"),
    [
        ("json", {"sarif": "sarif-stdout/2"}),
        ("sarif", {"audit": "audit-result/4"}),
        ("json", {"audit": "audit-result/99"}),
        ("json", {"audit": "audit-result/4", "extra": ["bad-marker/2"]}),
        ("json", {"audit": "audit-result/4", "extra": "bad-marker/2\n"}),
    ],
)
def test_audit_workflow_requires_only_the_selected_well_formed_capability(
    audit_workflow_step, format, capabilities
) -> None:
    result, report = audit_workflow_step(
        "",
        matching=False,
        format=format,
        version_record={
            "schema_version": 1,
            "kind": "version",
            "version": "0.9.0",
            "cli_contract": "odfa11y-cli/4",
            "capabilities": capabilities,
        },
    )
    assert result.returncode == 4
    assert b"ODFA11y CLI protocol mismatch" in result.stderr
    assert not report.exists()


@pytest.mark.parametrize(
    ("format", "status", "reply", "expected", "retained"),
    [
        (
            "json",
            2,
            '{"schema_version":3,"kind":"result","command":"audit",'
            '"outcome_kind":"errors","publications":{},"payload":{"schema_version":4,"inputs":[],"unmeasured_inputs":[],"interruption":null}}\n',
            2,
            True,
        ),
        (
            "sarif",
            1,
            '{"version":"2.1.0","runs":[{"tool":{"driver":{"name":"ODFA11y"}},"results":[{"ruleId":"META001"}],"invocations":'
            '[{"executionSuccessful":true,"exitCode":1}]}]}\n',
            1,
            True,
        ),
        (
            "sarif",
            3,
            '{"version":"2.1.0","runs":[{"tool":{"driver":{"name":"ODFA11y"}},"results":[],"invocations":'
            '[{"executionSuccessful":false,"exitCode":3}]}]}\n',
            3,
            True,
        ),
        (
            "json",
            3,
            '{"schema_version":3,"kind":"internal-failure","command":"audit",'
            '"outcome_kind":"execution-failure","publications":{"operation":"unknown"}}\n',
            3,
            True,
        ),
        (
            "sarif",
            0,
            '{"version":"2.1.0","runs":[{"tool":{"driver":{"name":"ODFA11y"}},"results":[],'
            '"invocations":[{"executionSuccessful":true,"exitCode":1}]}]}\n',
            3,
            False,
        ),
        ("sarif", 125, "", 125, False),
        (
            "json",
            2,
            '{"schema_version":3,"kind":"result","command":"audit",'
            '"outcome_kind":"errors","publications":{},"payload":{"schema_version":3,"inputs":[]}}\n',
            2,
            False,
        ),
        ("json", 0, "{}\n{}", 3, False),
        (
            "sarif",
            3,
            '{"version":"2.1.0","runs":[{"tool":{"driver":{"name":"ODFA11y"}},"results":[]}]}\n',
            3,
            False,
        ),
    ],
)
def test_audit_workflow_publishes_only_valid_report(
    audit_workflow_step, *, format: str, status: int, reply: str, expected: int, retained: bool
) -> None:
    result, report = audit_workflow_step(reply, status=status, format=format)
    assert result.returncode == expected, result.stderr
    assert report.exists() == retained
    if retained:
        assert report.read_bytes() == reply.encode("utf-8")
    else:
        assert b"no valid" in result.stderr
