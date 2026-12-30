# SPDX-License-Identifier: AGPL-3.0-only
"""Render privacy-preserving SARIF using explicit physical source identities."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote
lazy from collections.abc import Iterable

from odfa11y.capture import SourceIdentity
from odfa11y.contracts import JsonObject
from odfa11y.errors import InvalidOption, IoFailure, OdfA11yError
from odfa11y.evidence.redact import redacted_diagnostic
from odfa11y.rules.registry import RULES, Severity
lazy from odfa11y.report.model import Finding, Report

SCHEMA_URI = "https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json"
_LEVELS = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "note"}
_UNSAFE_LABEL = re.compile(
    r"(?:[a-z][a-z0-9+.-]*://[^/\s]*@|(?:/Users/|/home/|[A-Za-z]:[\\/]))", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class SarifSource:
    requested: Path
    resolved: Path
    device: int
    inode: int
    uri: str

    def check_capture(self, identity: SourceIdentity) -> None:
        if (identity.path, identity.device, identity.inode) != (
            self.resolved,
            self.device,
            self.inode,
        ):
            message = "SARIF source identity changed after preflight."
            raise InvalidOption(message)


@dataclass(frozen=True, slots=True)
class SarifSources:
    entries: tuple[SarifSource, ...]
    _index: dict[Path, SarifSource] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_index", {entry.requested: entry for entry in self.entries})

    def source(self, path: Path) -> SarifSource:
        selected = self._index.get(path)
        if selected is None:
            message = "SARIF requires a preflight identity for every report source."
            raise InvalidOption(message)
        return selected


def preflight_sarif(sources: Iterable[str | Path], source_root: str | Path | None) -> SarifSources:
    """Approve confined physical identities and their portable names before work."""
    root = preflight_sarif_root(source_root)
    entries = tuple(
        approve_sarif_source(source, root) for source in dict.fromkeys(map(Path, sources))
    )
    return SarifSources(entries)


def preflight_sarif_root(source_root: str | Path | None) -> Path:
    """Resolve the required source root once before document acquisition."""
    if source_root is None:
        message = "SARIF requires an explicit source root."
        raise InvalidOption(message)
    root = _resolved(Path(source_root))
    if not root.is_dir():
        message = "SARIF source root must be an existing directory."
        raise InvalidOption(message)
    return root


def approve_sarif_source(source: Path, root: Path) -> SarifSource:
    """Approve a single source without deciding applicability for other inputs."""
    selected = _resolved(source)
    if not selected.is_file() or not selected.is_relative_to(root):
        message = "SARIF source must be a file within the source root."
        raise InvalidOption(message)
    info = selected.stat()
    return SarifSource(
        source,
        selected,
        info.st_dev,
        info.st_ino,
        quote(selected.relative_to(root).as_posix(), safe="/"),
    )


def sarif_log(reports: Iterable[Report], *, sources: SarifSources) -> dict[str, Any]:
    """Build SARIF using only the source identities approved before acquisition."""
    items = list(reports)
    artifacts: dict[Path, int] = {}
    source_indices: dict[Path, int] = {}
    artifact_records: list[dict[str, Any]] = []
    for report in items:
        if not report.sources:
            message = "SARIF requires explicit source identities for every report."
            raise InvalidOption(message)
        for source in report.sources:
            if source in source_indices:
                continue
            approved = sources.source(source)
            if approved.resolved not in artifacts:
                artifacts[approved.resolved] = len(artifacts)
                artifact_records.append({"location": {"uri": approved.uri}})
            source_indices[source] = artifacts[approved.resolved]
    ids = sorted({finding.rule_id for report in items for finding in report.findings})
    if any(
        RULES.get(finding.rule_id) is not finding.rule
        for report in items
        for finding in report.findings
    ):
        msg = "SARIF findings must reference registered rules."
        raise InvalidOption(msg)
    descriptors = [_descriptor(rule_id) for rule_id in ids]
    rule_indices = {rule_id: index for index, rule_id in enumerate(ids)}
    results = [
        _result(finding, report, rule_indices[finding.rule_id], source_indices)
        for report in items
        for finding in report.findings
    ]
    return {
        "$schema": SCHEMA_URI,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "ODFA11y", "rules": descriptors}},
                "artifacts": artifact_records,
                "results": results,
            }
        ],
    }


def _descriptor(rule_id: str) -> dict[str, Any]:
    rule = RULES[rule_id]
    result: dict[str, Any] = {
        "id": rule.id,
        "shortDescription": {"text": rule.title},
        "defaultConfiguration": {"level": _LEVELS[rule.severity]},
        "properties": {"category": rule.category},
    }
    return result


def _result(
    finding: Finding, report: Report, rule_index: int, artifacts: dict[Path, int]
) -> dict[str, Any]:
    rule = finding.rule
    locations = []
    for source in report.sources:
        location: dict[str, Any] = {
            "physicalLocation": {"artifactLocation": {"index": artifacts[source]}},
        }
        if finding.location:
            _safe_label(finding.location.path)
            location["logicalLocations"] = [{"fullyQualifiedName": finding.location.path}]
            if finding.location.member:
                _safe_label(finding.location.member)
                location["properties"] = {"packageMember": finding.location.member}
        locations.append(location)
    result: dict[str, Any] = {
        "ruleId": rule.id,
        "ruleIndex": rule_index,
        "level": _LEVELS[finding.severity],
        "message": {"text": rule.title},
        "locations": locations,
        "properties": {"category": rule.category},
    }
    return result


def _safe_label(value: str) -> None:
    decoded = unquote(value)
    if (
        _UNSAFE_LABEL.search(decoded)
        or decoded.startswith(("/", "\\"))
        or re.search(r"[=\s](?:/|[A-Za-z]:[\\/])", decoded)
    ):
        msg = "SARIF logical location contains unsafe path or credential information."
        raise InvalidOption(msg)


def _resolved(source: Path) -> Path:
    try:
        return source.resolve(strict=True)
    except OSError:
        msg = "SARIF source identity cannot be resolved."
        raise IoFailure(msg) from None


def render_sarif(reports: Iterable[Report], *, source_root: Path) -> str:
    """Approve supplied reports' source paths and render their portable identities."""
    selected = tuple(reports)
    sources = preflight_sarif(
        (source for report in selected for source in report.sources), source_root
    )
    return json.dumps(sarif_log(selected, sources=sources), indent=2, ensure_ascii=False)


def sarif_diagnostic(error: OdfA11yError, *, exit_code: int | None) -> JsonObject:
    """Render a failure-only log without local recovery, paths or tool diagnostics."""
    return {
        "$schema": SCHEMA_URI,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "ODFA11y"}},
                "results": [],
                "invocations": [
                    {
                        "executionSuccessful": False,
                        **({"exitCode": exit_code} if exit_code is not None else {}),
                        "toolExecutionNotifications": [
                            {
                                "level": "error",
                                "descriptor": {"id": error.code},
                                "message": {"text": redacted_diagnostic(error.message)},
                            }
                        ],
                    }
                ],
            }
        ],
    }
