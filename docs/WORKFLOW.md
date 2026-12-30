# Document workflow

Restore the [locked environment](../README.md#start-here) and keep the original source.
Commands recognize packaged/flat ODF by declared media type and PDF by content.

## Audit

```sh
uv run --no-sync odfa11y --json audit original.odt --schema > before.json
uv run --no-sync odfa11y plan create original.odt --output reviewed.toml
```

Audit is read-only. Reports contain registered rules, [logical locations](RULES.md#locations),
typed facts and open questions. Paragraph style diagnostics are part of text audits.
Multiple inputs retain completed reports through later input/tool failures. CLI JSON is a
single [CLI envelope](CLI.md) on stdout. Its audit payload contains the `inputs` array
for one or several inputs, matching the [audit result](API.md).
[SARIF](SARIF.md) requires source preflight and refuses partial output on execution failure.

## Review and apply

Edit the [plan](PLAN.md): headers and fingerprints are already live. Replace the unanswered marker with
reviewed values in each question you answer. Unanswered blocks remain inert. Source
binding and fingerprints are mandatory; appearance does not establish intended semantics.

```sh
uv run --no-sync odfa11y remediate preview original.odt --plan reviewed.toml
uv run --no-sync odfa11y remediate publish original.odt --plan reviewed.toml --output reviewed.odt
```

Outcomes are `applied`, `unchanged` or `failed`. A candidate with any operation,
preservation or applicable schema failure is unpublished. Later independent outcomes
remain recorded. A passing preview exits 0 with `publication="preview"`; a refusal exits 2.
Use a separate reviewed plan for structural edits and ordinal language/link descriptions;
see [preservation boundaries](ACCESSIBILITY.md#preservation-boundaries).

## Check the publication

```sh
uv run --no-sync odfa11y doctor
uv run --no-sync odfa11y export reviewed.odt reviewed.pdf
uv run --no-sync odfa11y audit reviewed.pdf --pdf-target ua1 --strict
uv run --no-sync odfa11y compare original.odt reviewed.odt --diff-dir differences
```

Export requests tagging/PDF/UA-1. Check the actual PDF, the independent validator and
[fidelity](FIDELITY.md). [Native capability probes](CAPABILITIES.md) measure selected exporter behavior on the
installed tools; their results never waive a document-level failure.

## Retain evidence

```sh
uv run --no-sync odfa11y run original.odt --plan reviewed.toml \
  --output-dir evidence --profile production
uv run --no-sync odfa11y evidence verify evidence
```

| Profile | Required assurance |
| --- | --- |
| `source` | Source inspection, remediation and candidate audit. |
| `pdf` (default) | Source work plus native export, PDF audit and fidelity checks. |
| `production` | All stages plus required veraPDF. |

The warning policy is independent of workflow depth. `review` records warnings for
human disposition and `strict` makes them gate failures. The PDF target is selected
separately. Native publication availability depends on the qualified toolchain and family.

Source findings inform remediation; the candidate audit gates acceptance. Stages run whenever
their declared inputs exist: candidate findings do not prevent export, and validator failures do
not prevent fidelity. A refused candidate is never exported. Unsupported stages are
`not-applicable`; production requires PDF assurance. Required tools and plans are checked
before a run publishes output; batch preparation failures appear only in `batch.json`. [Evidence](EVIDENCE.md) retains completed artifacts and failures when the
output location can be safely published. Integrity verification checks recorded bytes.
Read the recorded `REVIEW.html` offline and perform the [human checks](ACCESSIBILITY.md#human-acceptance).
Use the [detached workflow](EVIDENCE.md#record-the-review-of-a-publication) to prepare and
finalize your decision, then verify the exact bundle with that review.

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
