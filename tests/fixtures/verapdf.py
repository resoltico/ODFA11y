# SPDX-License-Identifier: AGPL-3.0-only
"""Reviewed validator XML examples shared by transport and composition controls."""

from pathlib import Path
from xml.sax.saxutils import escape

REPORT = """<?xml version="1.0" encoding="utf-8"?>
<report>
  <buildInformation>
    <releaseDetails id="core" version="9.9.9" buildDate="x"></releaseDetails>
    <releaseDetails id="validation-model" version="9.9.9" buildDate="x"></releaseDetails>
  </buildInformation>
  <jobs><job>
    <item size="0"><name>fixture.pdf</name></item>
    <validationReport jobEndStatus="{status}" profileName="PDF/UA-1 validation profile"
        isCompliant="{compliant}">
      <details passedRules="1" failedRules="{failed}">
        {rules}
      </details>
    </validationReport>
  </job></jobs>
  <batchSummary totalJobs="1" failedToParse="0" encrypted="0" outOfMemory="0" veraExceptions="0">
    <validationReports compliant="{passed_jobs}" nonCompliant="{failed_jobs}"
        failedJobs="0">1</validationReports>
  </batchSummary>
</report>"""


def report_for(xml: str, pdf: Path) -> str:
    """Set the job item to the actual subject used by the test."""
    return xml.replace(
        '<item size="0"><name>fixture.pdf</name></item>',
        f'<item size="{pdf.stat().st_size}"><name>{escape(str(pdf.resolve()))}</name></item>',
    )


def report_xml(
    *, compliant: bool, status: str = "normal", failed: int | None = None, rules: str | None = None
) -> str:
    return REPORT.format(
        status=status,
        compliant=str(compliant).lower(),
        failed=int(not compliant) if failed is None else failed,
        rules=("" if compliant else FAILED_RULE) if rules is None else rules,
        passed_jobs=int(compliant),
        failed_jobs=int(not compliant),
    )


FAILED_RULE = """<rule specification="ISO 14289-1:2014" clause="7.1" testNumber="10"
    status="failed" failedChecks="4">
  <description>The catalog shall include DisplayDocTitle.</description>
  <check status="failed"><context>root/a</context><errorMessage>one</errorMessage></check>
  <check status="failed"><context>root/b</context><errorMessage>two</errorMessage></check>
  <check status="failed"><context>root/c</context><errorMessage>three</errorMessage></check>
  <check status="failed"><context>root/d</context><errorMessage>four</errorMessage></check>
</rule>
<rule specification="ISO 14289-1:2014" clause="6.2" testNumber="1" status="passed"
    failedChecks="0"><description>Fine.</description></rule>"""
