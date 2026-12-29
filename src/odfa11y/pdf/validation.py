# SPDX-License-Identifier: AGPL-3.0-only
"""Interpret bounded veraPDF XML independently of native process execution."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from lxml import etree

from odfa11y.contracts import Description
from odfa11y.errors import DIAGNOSTIC_CHARACTERS, ToolFailure
from odfa11y.report import Report
from odfa11y.rules import registry as rules
from odfa11y.rules.details import DETAIL_ITEMS, bounded_details
from odfa11y.safe_xml import parse_secure
from odfa11y.tool_identity import ToolIdentity

MAX_REPORT_BYTES = 32 * 1024 * 1024


class PdfTarget(StrEnum):
    """The explicitly requested built-in veraPDF validation target."""

    UA1 = "ua1"
    UA2 = "ua2"
    WTPDF_ACCESSIBILITY = "wt1a"
    WTPDF_REUSE = "wt1r"

    @property
    def meaning(self) -> str:
        return {
            self.UA1: "Validate against PDF/UA-1 (ISO 14289-1).",
            self.UA2: "Validate against PDF/UA-2 (ISO 14289-2).",
            self.WTPDF_ACCESSIBILITY: "Validate against WTPDF 1.0 at the accessibility level.",
            self.WTPDF_REUSE: "Validate against WTPDF 1.0 at the reuse level.",
        }[self]

    @property
    def report_name(self) -> str:
        # Exact profileName values observed with Greenfield 1.30.4. The XML
        # does not carry the flavour identifier used by the command line.
        return {
            self.UA1: "PDF/UA-1 validation profile",
            self.UA2: "PDF/UA-2 + Tagged PDF validation profile",
            self.WTPDF_ACCESSIBILITY: "WTPDF 1.0 Accessibility validation profile",
            self.WTPDF_REUSE: "WTPDF 1.0 Reuse validation profile",
        }[self]


@dataclass(frozen=True, slots=True)
class ValidationJob:
    """The expected subject of a single-file validator report."""

    path: Path
    size: int

    @classmethod
    def for_file(cls, pdf: str | Path) -> ValidationJob:
        path = Path(pdf).resolve(strict=True)
        return cls(path, path.stat().st_size)


@dataclass(frozen=True, slots=True)
class ValidationIdentity:
    version: str
    profile: str
    compliant: bool
    failed_rules: int


@dataclass(frozen=True, slots=True)
class ValidationMeasurements:
    """Measurements produced by pdf-validation analysis; None denotes unmeasured data."""

    producer: Literal["pdf-validation"] = field(default="pdf-validation", init=False)
    identity: Annotated[
        ValidationIdentity | None,
        Description("Validator identity, profile, verdict and failed-rule count."),
    ] = None


@dataclass(frozen=True, slots=True)
class RuleObservation:
    specification: str
    clause: str
    test_number: str
    failed_checks: int


@dataclass(frozen=True, slots=True)
class FailedRule(RuleObservation):
    """One failed validation rule with its standard clause and sample failing contexts."""

    description: str
    contexts: tuple[str, ...]
    messages: tuple[str, ...]

    @property
    def observation(self) -> RuleObservation:
        return RuleObservation(
            self.specification, self.clause, self.test_number, self.failed_checks
        )


@dataclass(frozen=True, slots=True)
class VeraPdfResult:
    """A completed validation: who ran, which profile, the verdict and the raw report."""

    identity: ToolIdentity
    profile: str
    compliant: bool
    failures: tuple[FailedRule, ...]
    raw_xml: str
    xml_root: etree._Element
    returncode: Literal[0, 1]

    @property
    def verdict(self) -> ValidationIdentity:
        return ValidationIdentity(
            self.identity.version, self.profile, self.compliant, len(self.failures)
        )


def add_verapdf_findings(report: Report, result: VeraPdfResult) -> None:
    """Record the verdict, validator identity and one finding per failed rule."""
    report.measure(ValidationMeasurements(identity=result.verdict))
    for failure in result.failures:
        report.raise_(
            rules.PDFUA001,
            f"{failure.specification} clause {failure.clause} test {failure.test_number}: "
            f"{failure.description}",
            details={
                **_normative_details(failure),
                "contexts": list(failure.contexts),
                "messages": list(failure.messages),
            },
        )


def matching_verapdf_findings(
    findings: Sequence[Mapping[str, object]], result: VeraPdfResult
) -> bool:
    """Check one recorded finding per failed rule, excluding diagnostic text."""
    if len(findings) != len(result.failures):
        return False
    for finding, failure in zip(findings, result.failures, strict=True):
        details = finding.get("details")
        if finding.get("rule_id") != rules.PDFUA001.id or not isinstance(details, Mapping):
            return False
        expected = bounded_details(_normative_details(failure))
        if any(details.get(name) != value for name, value in expected.items()):
            return False
    return True


def _normative_details(failure: FailedRule) -> dict[str, str | int]:
    return {
        "specification": failure.specification,
        "clause": failure.clause,
        "test_number": failure.test_number,
        "failed_checks": failure.failed_checks,
    }


def parse_validation(
    xml: bytes,
    *,
    job: ValidationJob,
    target: PdfTarget,
    identity: ToolIdentity,
    returncode: int,
    stderr: str = "",
) -> VeraPdfResult:
    if len(xml) > MAX_REPORT_BYTES:
        message = f"veraPDF report exceeds {MAX_REPORT_BYTES} bytes"
        raise ToolFailure(message)
    try:
        raw_xml = xml.decode("utf-8")
        root = parse_secure(xml)
    except (UnicodeDecodeError, etree.XMLSyntaxError) as exc:
        msg = "Could not parse the veraPDF report as XML."
        raise ToolFailure(
            msg,
            details=(
                f"stdout={xml[:DIAGNOSTIC_CHARACTERS]!r}\nstderr={stderr[:DIAGNOSTIC_CHARACTERS]!r}"
            ),
        ) from exc
    report = _job_report(root, job, target)
    _check_model(root, identity)
    compliant = report.get("isCompliant") == "true"
    failures = _report_failures(report)
    _check_summary(root, compliant)
    if returncode != (0 if compliant else 1):
        message = "veraPDF exit status contradicts the report verdict."
        raise ToolFailure(message)
    return VeraPdfResult(
        identity=identity,
        profile=target.report_name,
        compliant=compliant,
        failures=failures,
        raw_xml=raw_xml,
        xml_root=root,
        returncode=returncode,
    )


def _job_report(root: etree._Element, job: ValidationJob, target: PdfTarget) -> etree._Element:
    report = _single(root, "validationReport")
    reported_job = _single(root, "job")
    jobs = _single(root, "jobs")
    if (
        etree.QName(root).localname != "report"
        or reported_job.getparent() is not jobs
        or jobs.getparent() is not root
        or report.getparent() is not reported_job
    ):
        message = "veraPDF report has an invalid job structure."
        raise ToolFailure(message)
    if report.get("jobEndStatus") != "normal":
        message = "veraPDF could not process the PDF normally."
        raise ToolFailure(message)
    if report.get("profileName") != target.report_name:
        message = f"veraPDF report does not match the requested {target} profile."
        raise ToolFailure(message)
    if report.get("isCompliant") not in {"true", "false"}:
        message = "veraPDF report has a malformed isCompliant value."
        raise ToolFailure(message)
    _check_item(reported_job, job)
    return report


def _check_item(reported_job: etree._Element, job: ValidationJob) -> None:
    item = _single(reported_job, "item")
    name = _single(item, "name")
    reported_path = name.text or ""
    matches_path = (
        Path(reported_path) == job.path
        if job.path.is_absolute()
        else reported_path == job.path.as_posix()
    )
    if (
        item.getparent() is not reported_job
        or name.getparent() is not item
        or not matches_path
        or item.get("size") != str(job.size)
    ):
        message = "veraPDF report does not match the requested PDF job."
        raise ToolFailure(message)


def label_retained_job(root: etree._Element, artifact_name: str) -> None:
    """Replace the native path in a redacted copy of a validated report."""
    _single(_single(_single(root, "job"), "item"), "name").text = artifact_name


def _check_model(root: etree._Element, identity: ToolIdentity) -> None:
    build = _single(root, "buildInformation")
    for component in ("core", "validation-model"):
        versions = [
            node.get("version")
            for node in _elements(build, "releaseDetails")
            if node.get("id") == component and node.getparent() is build
        ]
        if versions != [identity.version]:
            message = f"veraPDF report {component} does not match the selected version."
            raise ToolFailure(message)


def _check_summary(root: etree._Element, compliant: bool) -> None:
    summary = _single(root, "batchSummary")
    reports = _single(summary, "validationReports")
    expected_batch = {
        "totalJobs": "1",
        "failedToParse": "0",
        "encrypted": "0",
        "outOfMemory": "0",
        "veraExceptions": "0",
    }
    expected_reports = {
        "compliant": "1" if compliant else "0",
        "nonCompliant": "0" if compliant else "1",
        "failedJobs": "0",
    }
    if (
        summary.getparent() is not root
        or reports.getparent() is not summary
        or reports.text != "1"
        or any(summary.get(name) != value for name, value in expected_batch.items())
        or any(reports.get(name) != value for name, value in expected_reports.items())
    ):
        message = "veraPDF job summary contradicts the report verdict."
        raise ToolFailure(message)


def _single(root: etree._Element, local_name: str) -> etree._Element:
    matches = tuple(_elements(root, local_name))
    if len(matches) != 1:
        message = f"veraPDF report must contain exactly one {local_name} element."
        raise ToolFailure(message)
    return matches[0]


def _report_failures(report: etree._Element) -> tuple[FailedRule, ...]:
    details = list(_elements(report, "details"))
    if len(details) != 1 or details[0].get("failedRules") is None:
        message = "veraPDF report has incomplete rule details."
        raise ToolFailure(message)
    failures = tuple(
        _failed_rule(rule) for rule in _elements(report, "rule") if rule.get("status") == "failed"
    )
    declared = _reported_count(details[0].get("failedRules"), "failedRules")
    if declared != len(failures) or (report.get("isCompliant") == "true") != (declared == 0):
        message = "veraPDF verdict, failedRules count and failed rule details are inconsistent."
        raise ToolFailure(message)
    return failures


def _failed_rule(rule: etree._Element) -> FailedRule:
    specification = _rule_field(rule, "specification")
    clause = _rule_field(rule, "clause")
    test_number = _rule_field(rule, "testNumber")
    if _reported_count(test_number, "testNumber") == 0:
        message = "veraPDF failed rule has an invalid testNumber."
        raise ToolFailure(message)
    total = _reported_count(rule.get("failedChecks"), "failedChecks")
    shown: list[etree._Element] = []
    emitted = 0
    for check in _elements(rule, "check"):
        if check.get("status") == "failed":
            emitted += 1
            if len(shown) < DETAIL_ITEMS:
                shown.append(check)
    if total < max(1, emitted):
        message = "veraPDF failed rule has an inconsistent failedChecks count."
        raise ToolFailure(message)
    return FailedRule(
        specification=specification,
        clause=clause,
        test_number=test_number,
        description=_child_text(rule, "description"),
        failed_checks=total,
        contexts=tuple(_child_text(check, "context") for check in shown),
        messages=tuple(_child_text(check, "errorMessage") for check in shown),
    )


def _rule_field(rule: etree._Element, name: str) -> str:
    value = rule.get(name)
    if not value or not value.strip():
        message = f"veraPDF failed rule is missing {name}."
        raise ToolFailure(message)
    return value


def _elements(root: etree._Element, local_name: str):
    return (node for node in root.iter("*") if etree.QName(node).localname == local_name)


def _child_text(root: etree._Element, local_name: str) -> str:
    return next(
        (
            (node.text or "").strip()
            for node in root
            if isinstance(node.tag, str) and etree.QName(node).localname == local_name
        ),
        "",
    )


def _reported_count(value: str | None, field: str) -> int:
    if value is None:
        message = f"veraPDF report is missing {field}."
        raise ToolFailure(message)
    try:
        result = int(value) if re.fullmatch(r"[+-]?[0-9]+", value.strip()) else -1
        if result >= 0:
            return result
    except ValueError:
        pass
    message = f"veraPDF report has a malformed {field} value."
    raise ToolFailure(message)
