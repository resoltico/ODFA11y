# SPDX-License-Identifier: AGPL-3.0-only
"""Run repository checks with the restored development environment."""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGES = (
    "lint",
    "types",
    "boundaries",
    "reference",
    "unit",
    "integration",
    "build",
    "release",
    "audit",
)


def commands(
    stage: str, *, notes_output: Path | None = None, draft_bundle: Path | None = None
) -> tuple[list[str], ...]:
    """Return the commands owned by a check stage."""
    python = sys.executable
    match stage:
        case "lint":
            return (
                [python, "-m", "ruff", "check", "."],
                [python, "-m", "ruff", "format", "--check", "."],
            )
        case "audit":
            return ([python, "-m", "tools.audit_dependencies"],)
        case "types":
            return ([python, "-m", "ty", "check"],)
        case "boundaries":
            return (
                [python, "-m", "tach", "check", "--dependencies", "--interfaces"],
                [python, "-m", "tach", "check-external"],
                [python, "-m", "tools.architecture"],
            )
        case "reference":
            return ([python, "-m", "tools.generate_reference", "--check"],)
        case "unit":
            return (
                [
                    python,
                    "-m",
                    "pytest",
                    "--ignore=tests/integration",
                    "-n",
                    "auto",
                    "--cov",
                    "--hypothesis-profile=required",
                    "--hypothesis-show-statistics",
                ],
            )
        case "integration":
            return (
                [python, "-m", "pytest", "tests/integration", "-n", "2", "--max-worker-restart=0"],
            )
        case "build":
            return ([python, "-m", "tools.build_distributions"],)
        case "release":
            return (
                [
                    python,
                    "-m",
                    "tools.check_release",
                    "--qualify",
                    "dist",
                    *(["--notes-output", str(notes_output)] if notes_output is not None else []),
                    *(["--draft-bundle", str(draft_bundle)] if draft_bundle is not None else []),
                ],
            )
        case _:
            raise ValueError(stage)


def main() -> int:
    """Run requested stages in order, stopping at the first failure."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stages", nargs="+", choices=(*STAGES, "all"), help="Checks to run, in order."
    )
    outputs = parser.add_mutually_exclusive_group()
    outputs.add_argument(
        "--notes-output", type=Path, help="Write changelog notes during release qualification."
    )
    outputs.add_argument(
        "--draft-bundle",
        type=Path,
        help="Publish artifacts, notes and checksums in a fresh directory.",
    )
    args = parser.parse_args()
    if (args.notes_output is not None or args.draft_bundle is not None) and args.stages != [
        "release"
    ]:
        parser.error("Release outputs require the dedicated release stage. Run other checks first.")
    stages = [stage for name in args.stages for stage in (STAGES if name == "all" else (name,))]
    for stage in stages:
        for command in commands(
            stage, notes_output=args.notes_output, draft_bundle=args.draft_bundle
        ):
            sys.stderr.write(f"{stage}: {' '.join(command)}\n")
            try:
                result = subprocess.run(command, cwd=ROOT, check=False, shell=False)  # noqa: S603  Trusted tool arguments.
            except OSError as error:
                sys.stderr.write(f"Cannot run {stage}: {error}\n")
                return 1
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
