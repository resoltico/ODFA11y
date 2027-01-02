# SPDX-License-Identifier: AGPL-3.0-only
"""The one required check: the ruleset, the gate job and the jobs it waits for must agree."""

import json
import re
import sys

import pytest

from tests.fixtures.paths import REPOSITORY
from tools.check import commands as check_commands
from tools.check import main as check_main

ROOT = REPOSITORY
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text(encoding="utf-8")
RULESET = json.loads((ROOT / ".github/rulesets/default-branch.json").read_text(encoding="utf-8"))
GITHUB_ACTIONS_APP_ID = 15368


def job_block(job_id: str) -> str:
    """Return the text of a top-level workflow job.

    Returns
    -------
    str
        The job's lines up to the next top-level job.

    """
    match = re.search(rf"^  {re.escape(job_id)}:\n((?:    .*\n|\n)+)", WORKFLOW, re.MULTILINE)
    assert match, f"job {job_id} not found"
    return match.group(1)


def job_ids() -> list[str]:
    """List the workflow's top-level job ids.

    Returns
    -------
    list[str]
        Job ids in file order.

    """
    jobs = WORKFLOW.split("\njobs:\n", 1)[1]
    return re.findall(r"^  ([a-z][a-z0-9-]*):\n", jobs, re.MULTILINE)


def test_the_ruleset_requires_exactly_the_gate_job_by_its_display_name() -> None:
    gate_name = re.search(r"^    name: (.+)$", job_block("ci-gate"), re.MULTILINE)
    assert gate_name
    checks = next(
        rule["parameters"]["required_status_checks"]
        for rule in RULESET["rules"]
        if rule["type"] == "required_status_checks"
    )
    assert checks == [{"context": gate_name.group(1), "integration_id": GITHUB_ACTIONS_APP_ID}]


def test_the_gate_always_runs_and_waits_for_every_other_non_release_job() -> None:
    block = job_block("ci-gate")
    assert "if: always()" in block
    needed = re.search(r"needs: \[(.+)\]", block)
    assert needed
    waited = {name.strip() for name in needed.group(1).split(",")}
    assert waited == set(job_ids()) - {"ci-gate", "draft"}


def test_the_release_job_requires_the_gate_and_uses_the_qualified_artifact() -> None:
    draft = job_block("draft")
    assert "needs: [ci-gate, distributions]" in draft
    assert "artifact-ids: ${{ needs.distributions.outputs.artifact-id }}" in draft


def test_a_draft_release_is_created_only_by_a_manual_run_on_main() -> None:
    block = job_block("draft")
    assert (
        "if: github.event_name == 'workflow_dispatch' && inputs.release"
        " && github.ref == 'refs/heads/main'" in block
    )
    assert "environment: release" in block
    assert "--target" in block
    assert "--verify-tag" not in block
    assert "refs/tags" not in block


def test_the_gate_demands_success_not_merely_absence_of_failure() -> None:
    assert '.result == "success"' in job_block("ci-gate")


def test_the_ruleset_blocks_deletion_and_history_rewrites() -> None:
    assert {rule["type"] for rule in RULESET["rules"]} >= {"deletion", "non_fast_forward"}


def test_check_triggers_cover_prs_main_tags_and_manual_branch_runs() -> None:
    triggers = WORKFLOW.split("\nenv:", 1)[0]
    assert '  push:\n    branches: [main]\n    tags: ["v*"]\n' in triggers
    assert "  pull_request:\n" in triggers
    assert "  workflow_dispatch:\n" in triggers
    assert "paths:" not in triggers
    assert "paths-ignore:" not in triggers
    # These jobs also run on manually selected branches; only release creation is restricted.
    for job in ("static", "test"):
        assert not re.search(r"^    if:", job_block(job), re.MULTILINE)


def test_tag_and_manual_release_runs_cannot_restore_go_analysis_caches() -> None:
    cache = re.search(
        r"- name: Restore pinned Go analysis tools\n((?: {8}.*\n)+)",
        WORKFLOW,
    )
    assert cache is not None
    block = cache.group(1)
    assert "if: github.event_name != 'workflow_dispatch' || !inputs.release" in block
    assert "lookup-only: ${{ startsWith(github.ref, 'refs/tags/') }}" in block


def test_parallel_native_tests_still_require_tools_and_reject_worker_crashes() -> None:
    for job in ("test", "macos"):
        integration = job_block(job)
        assert 'ODFA11Y_REQUIRE_INTEGRATION: "1"' in integration
        assert "python -m tools.check integration" in integration
    commands = check_commands("integration")
    assert commands == (
        [sys.executable, "-m", "pytest", "tests/integration", "-n", "2", "--max-worker-restart=0"],
    )
    assert "os: [ubuntu-latest, windows-latest]" in job_block("test")
    assert "runs-on: macos-15" in job_block("macos")


def test_native_installer_has_a_bounded_step_and_one_checked_path_per_application() -> None:
    for job in ("test", "macos"):
        block = job_block(job)
        assert "timeout-minutes: 20" in block
        assert "tools.install_libreoffice" in block
        assert "tools.install_verapdf" in block
        assert "curl.exe" not in block
        assert "Invoke-WebRequest" not in block


def test_mac_runner_waits_for_portable_checks_and_the_pinned_installer() -> None:
    prefetch = job_block("macos-inputs")
    assert "needs: [static, test, distributions]" in prefetch
    assert "runs-on: ubuntu-latest" in prefetch
    assert "tools.install_libreoffice --prefetch-macos" in prefetch
    assert "name: macos-libreoffice-attempt-${{ github.run_attempt }}" in prefetch
    macos = job_block("macos")
    assert "needs: [macos-inputs, distributions]" in macos
    assert "artifact-ids: ${{ needs.macos-inputs.outputs.artifact-id }}" in macos
    assert '[[ "$ARTIFACT_ID" =~ ^[0-9]+$ ]]' in macos
    assert '--macos-archive "$RUNNER_TEMP/macos-inputs/libreoffice.dmg"' in macos


def test_go_cache_identity_uses_the_same_pins_as_the_scanner_commands() -> None:
    static = job_block("static")
    for package in ("ODFA11Y_ACTIONLINT_PACKAGE", "ODFA11Y_GITLEAKS_PACKAGE"):
        assert f"${{{{ env.{package} }}}}" in static
        assert f'go run "${package}"' in static
        assert re.search(rf"^  {package}: \".+@v[0-9.]+\"$", WORKFLOW, re.MULTILINE)
    assert "hashFiles('.github/workflows/checks.yml')" not in static
    assert "actions/cache/restore@" in static
    assert "actions/cache/save@" in static
    assert "restore-keys:" not in static


def test_dependency_caches_are_saved_only_from_main_and_release_caches_are_bypassed() -> None:
    main_push = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    for job in ("static", "distributions", "test", "macos"):
        block = job_block(job)
        assert f"save-cache: ${{{{ {main_push} }}}}" in block
        assert (
            "cache-dependency-glob: |\n            uv.lock\n"
            "            pyproject.toml\n            .python-version" in block
        )
        assert (
            "restore-cache: ${{ github.event_name != 'workflow_dispatch' || !inputs.release }}"
            in block
        )
    assert f"if: {main_push} && steps.go-cache-restore.outputs.cache-hit != 'true'" in job_block(
        "static"
    )
    assert "enable-cache: false" in job_block("draft")


def test_draft_creation_requires_successful_state_queries_and_verifies_downloaded_assets() -> None:
    draft = job_block("draft")
    assert 'tools.github_release absent "$REPOSITORY" "$RELEASE_TAG"' in draft
    assert 'tools.github_release draft "$REPOSITORY" "$RELEASE_TAG"' in draft
    assert '--target "$GITHUB_SHA" --bundle "$RUNNER_TEMP/release-draft"' in draft
    assert '--draft-bundle "$RUNNER_TEMP/release-draft"' in draft
    assert "tools.github_release preflight" in draft
    assert draft.count('>> "$GITHUB_OUTPUT"') == 2
    assert "BUNDLE_IDENTITY: ${{ steps.qualification.outputs.identity }}" in draft
    assert draft.count("BUNDLE_IDENTITY: ${{ steps.bundle.outputs.identity }}") == 3
    assert draft.count('--expect-identity "$BUNDLE_IDENTITY"') == 4
    assert "${{ runner.temp }}/release-draft/${{ steps.bundle.outputs.wheel }}" in draft
    assert "${{ runner.temp }}/release-draft/${{ steps.bundle.outputs.archive }}" in draft
    for member in ("wheel", "archive", "checksums", "notes"):
        assert f"{member.upper()}: ${{{{ steps.bundle.outputs.{member} }}}}" in draft
        assert f'"$RUNNER_TEMP/release-draft/${member.upper()}"' in draft
    assert draft.index("tools.github_release preflight") < draft.index(
        "tools.github_release absent"
    )
    assert draft.index("tools.github_release absent") < draft.index(
        "actions/attest-build-provenance"
    )
    assert (
        draft.index("actions/attest-build-provenance")
        < draft.index("Recheck the draft bundle and create draft GitHub release")
        < draft.index("gh release create")
    )
    assert "sha256sum" not in draft
    assert "gh release view" not in draft
    assert "2>&1" not in draft
    assert draft.index("tools.github_release absent") < draft.index("gh release create")
    assert draft.index("gh release create") < draft.index("tools.github_release draft")
    verified = draft.index("tools.github_release draft")
    assert verified < draft.index("Retain the verified draft bundle")
    assert "name: verified-release-draft-attempt-${{ github.run_attempt }}" in draft
    assert "QUALIFIED_DRAFT_IDENTITY: ${{ steps.bundle.outputs.identity }}" in draft
    assert "DRAFT_ARTIFACT_ID: ${{ steps.retain-draft.outputs.artifact-id }}" in draft


def test_release_qualification_uses_the_central_checker_and_clean_rebuild_smoke_path() -> None:
    candidate = job_block("distributions")
    assert "python -m tools.check build release" in candidate
    assert "name: release-distributions-attempt-${{ github.run_attempt }}" in candidate
    assert "artifact-id: ${{ steps.upload.outputs.artifact-id }}" in candidate
    for job in ("test", "macos"):
        consumer = job_block(job)
        assert "artifact-ids: ${{ needs.distributions.outputs.artifact-id }}" in consumer
        assert "python -m tools.qualify_build --installed-only dist" in consumer
        assert "python -m tools.check build release" not in consumer
    commands = check_commands("release")
    assert commands == ([sys.executable, "-m", "tools.check_release", "--qualify", "dist"],)


@pytest.mark.parametrize("flag", ["--notes-output", "--draft-bundle"])
def test_compound_release_commands_refuse_publication_options_before_running_gates(
    tmp_path, monkeypatch, flag
):
    output = tmp_path / "previous-output"
    output.write_bytes(b"preserved")
    monkeypatch.setattr(sys, "argv", ["tools.check", "release", "audit", flag, str(output)])
    with pytest.raises(SystemExit) as failure:
        check_main()
    assert failure.value.code == 2
    assert output.read_bytes() == b"preserved"


def test_release_refuses_two_output_modes(tmp_path, monkeypatch):
    options = [
        "tools.check",
        "release",
        "--notes-output",
        str(tmp_path / "notes"),
        "--draft-bundle",
        str(tmp_path / "draft"),
    ]
    monkeypatch.setattr(sys, "argv", options)
    with pytest.raises(SystemExit) as failure:
        check_main()
    assert failure.value.code == 2
    assert list(tmp_path.iterdir()) == []
