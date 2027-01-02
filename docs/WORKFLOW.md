# Document workflow

[Install ODFA11y](../README.md#start-here) and keep the original document. Use
[the bundled walkthrough](WALKTHROUGH.md#installed-wheel-source-only-walkthrough)
to practise without installing any native applications. Commands accept packaged
and flat ODF, and audit recognizes PDF input by its contents.

## Audit

```sh
odfa11y audit original.odt --schema
odfa11y plan create original.odt --output reviewed.toml
```

Audit reads the source and reports findings, [logical locations](RULES.md#locations),
observations and review questions. Use `odfa11y --json audit` for one structured
[CLI response](CLI.md). With multiple inputs, completed reports survive a later
failure or interruption. [SARIF output](SARIF.md) requires source preflight.

## Review and apply

Open the [plan](PLAN.md) in a text editor. Replace `unanswered = true` only in
questions you can answer. Keep the generated source hash and fingerprints. Check
the plan against the exact source before applying it.

```sh
odfa11y plan check original.odt reviewed.toml
odfa11y remediate preview original.odt --plan reviewed.toml
```

Preview shows proposed changes and remaining findings without writing a candidate.
An edit can be applied while a related finding remains. Inspect both before continuing.

## Retain evidence

Use one run to apply the plan, inspect the candidate and retain the evidence. Select
the profile required for your task. Start with `source` to review the ODF candidate.

```sh
odfa11y run original.odt --plan reviewed.toml --output-dir evidence --profile source
odfa11y evidence verify evidence
```

| Profile | Required work |
| --- | --- |
| `source` | Source inspection, remediation, and candidate audit. |
| `pdf` (default) | Source work, native export, PDF audit, and fidelity checks. |
| `production` | All stages, including independent veraPDF validation. |

The warning policy is independent of profile. `review` records warnings for human
disposition. `strict` makes them gate failures. Export targets depend on the document
family and the [qualified native toolchain](QUALIFICATION.md).

Source findings inform remediation. Candidate findings gate acceptance. Independent
stages can still run when their inputs exist, so a failed validator does not prevent
fidelity comparison. A candidate refused by remediation guards is unavailable for
export. Preparation failures have no item bundle and appear in the live batch result
and `batch.json` for [batch runs](BATCH.md).

Open the recorded `REVIEW.html` in a browser. Verification checks the retained bytes
and reports distribution disposition separately. A verified bundle can still be
blocked or incomplete for distribution. Perform the [human checks](ACCESSIBILITY.md#human-acceptance)
and [record a detached review](EVIDENCE.md#record-the-review-of-a-publication) for
a candidate PDF that is ready to review.

## Check the publication

Use standalone commands when you need one operation instead of an evidence run.
Supply a reviewed source candidate and the appropriate native tools.

```sh
odfa11y doctor
odfa11y remediate publish original.odt --plan reviewed.toml --output reviewed.odt
odfa11y export reviewed.odt reviewed.pdf
odfa11y audit reviewed.pdf --pdf-target ua1 --strict
odfa11y compare original.odt reviewed.odt --diff-dir differences
```

A guarded remediation publishes to the selected destination. A native export asks
LibreOffice for PDF/UA-1. Assess the actual result with the validator,
[fidelity policy](FIDELITY.md), and a human review of the exported document.

## Inspect workflow settings

Use `odfa11y config show` to see each resolved value, where it came from and whether
it applies to the selected profile. For PDF targets, inspection distinguishes an
inactive selection from an unqualified pairing or a pairing that still needs a
qualified Writer installation. The workflow options in `run --help` and
`batch run --help` describe the same profile rules. Standalone `audit` can validate
PDF targets independently of these native-export rules. Command-line values take precedence over supported
environment values, named TOML and defaults. The application validates every supplied
channel, including values later overridden. Named file tool paths are relative to that
file. Native tool overrides on the command line and in Python apply only when the chosen
profile needs the tool. A named configuration can carry those values into multiple
profiles, and inspection identifies which are inactive.

The evidence byte budget accepts whole positive byte counts up to 9,007,199,254,740,991,
the largest safe integer in interoperable JSON. Run records and drafts have separate
encoded file limits. Native call timeouts and the operation wall time are separate budgets.

## Resolve a refusal

Create and review a newly bound plan with `odfa11y plan create NEW_SOURCE --output NEW_PLAN`.
Review each answer against the changed source. For `NATIVE001`/`NATIVE002`/`NATIVE003`, inspect the
[native context](ACCESSIBILITY.md#native-document-context-and-declared-dependencies).
For schema failures, inspect the introduced violations. For fidelity failures, review
actual differences before changing policy. Use a fresh evidence directory after interruption.

[Generated command reference](CLI.md#exit-statuses) owns exit values and precedence.
Progress updates use interactive text stderr. Redirected streams, JSON and raw SARIF
carry no progress. A disconnected progress stream does not stop document work.

## Open the document at an established location

In Writer, use an existing unique authored bookmark through Navigator's Bookmarks
list. If the evidence names a heading and it is uniquely recognizable in Writer's
Headings list, use that heading as a starting point and confirm the surrounding
content before editing. A generated element ordinal, XML member path or
page-coordinate observation is diagnostic only. Verify the candidate against the
reviewed source and use the actual PDF and reader for publication assessment.
