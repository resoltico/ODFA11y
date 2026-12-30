# SPDX-License-Identifier: AGPL-3.0-only
"""Independent public callers must keep schema diagnostics and gates isolated."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from pathlib import Path
from threading import Barrier

from odfa11y import api
from odfa11y.odf import PackageStorage
from tests.fixtures.plans import plan_header
from tests.fixtures.writer import make_minimal_odt


def _fixtures(tmp_path: Path) -> tuple[Path, ...]:
    clean = make_minimal_odt(tmp_path / "clean.odt")
    invalid = []
    for name, member, needle, replacement in (
        ("paragraph", "content.xml", b">Body paragraph.", b' office:version="1.4">Body paragraph.'),
        ("metadata", "meta.xml", b"<office:meta>", b'<office:meta office:version="1.4">'),
        (
            "manifest",
            "META-INF/manifest.xml",
            b"<manifest:manifest",
            b'<manifest:manifest manifest:fictional="true"',
        ),
    ):
        package = PackageStorage(clean)
        content = package.read(member)
        assert needle in content
        package.write_member(member, content.replace(needle, replacement, 1))
        path = tmp_path / f"bad-{name}.odt"
        package.save(path)
        invalid.append(path)
    math = tmp_path / "bad-math.fodt"
    sample = files("odfa11y").joinpath("examples/first-run.fodt").read_text()
    root = (
        '<math:math xmlns:math="http://www.w3.org/1998/Math/MathML">'
        "<math:mfrac><math:mi>x</math:mi></math:mfrac></math:math>"
    )
    body = "<text:p><draw:frame><draw:object>" + root + "</draw:object></draw:frame></text:p>"
    assert "</office:text>" in sample
    math.write_text(sample.replace("</office:text>", body + "</office:text>", 1))
    return clean, *invalid, math


def _simultaneous[T](
    sources: tuple[Path, ...], observe: Callable[[Path, str], T], *, rounds: int
) -> list[tuple[Path, T]]:
    tasks = sources * 2
    synchronize = Barrier(len(tasks), timeout=30)

    def worker(indexed: tuple[int, Path]) -> list[tuple[Path, T]]:
        index, source = indexed
        observed = []
        for attempt in range(rounds):
            synchronize.wait()
            observed.append((source, observe(source, f"parallel-{index}-{attempt}")))
        return observed

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        return [item for batch in pool.map(worker, enumerate(tasks)) for item in batch]


def test_parallel_public_audits_preserve_serial_diagnostics_across_grammars(tmp_path: Path) -> None:
    sources = _fixtures(tmp_path)

    def inspect(source: Path, _id: str):
        result = api.audit(source, schema=True, strict=True)
        findings = tuple(
            f.as_dict()
            for report in result.reports
            for f in report.findings
            if f.rule_id == "SCHEMA001"
        )
        return result.outcome_kind, findings

    expected = {source: inspect(source, "serial") for source in sources}
    clean, paragraph, metadata, manifest, math = sources
    assert expected[clean] == (api.OutcomeKind.PASSED, ())
    for source in (paragraph, metadata, manifest):
        assert expected[source][0] is api.OutcomeKind.STRICT_WARNINGS
        assert expected[source][1]
    assert expected[math][0] is api.OutcomeKind.ERRORS
    assert [expected[p][1][0]["location"]["member"] for p in (paragraph, metadata, manifest)] == [
        "content.xml",
        "meta.xml",
        "META-INF/manifest.xml",
    ]
    assert expected[math][1][0]["location"]["path"] == "document"
    for source, result in _simultaneous(sources, inspect, rounds=16):
        assert result == expected[source], source.name


def test_parallel_public_runs_keep_strict_candidate_gate_and_zero_regressions(
    tmp_path: Path,
) -> None:
    sources = _fixtures(tmp_path)[:3]
    plans = {}
    for source in sources:
        plan = source.with_suffix(".toml")
        plan.write_text(
            plan_header(source)
            + '\n[decisions."document.metadata"]\ntitle = "Reviewed parallel title"\n'
        )
        plans[source] = plan

    def run(source: Path, name: str):
        result = api.run(
            source,
            plans[source],
            tmp_path / name,
            profile=api.Profile.SOURCE,
            warning_policy=api.WarningPolicy.STRICT,
        )
        remediation = next(
            stage.remediation for stage in result.stages if stage.name is api.Stage.REMEDIATE
        )
        assert remediation is not None
        return result.outcome_kind, result.failed_stage, remediation.schema.new_count

    expected = {source: run(source, f"serial-{source.stem}") for source in sources}
    assert list(expected.values()) == [
        (api.OutcomeKind.PASSED, None, 0),
        (api.OutcomeKind.STRICT_WARNINGS, api.Stage.AUDIT_REMEDIATED, 0),
        (api.OutcomeKind.STRICT_WARNINGS, api.Stage.AUDIT_REMEDIATED, 0),
    ]
    for source, result in _simultaneous(sources, run, rounds=10):
        assert result == expected[source], source.name
