# Evidence bundles

Use `run --output-dir DIR` to retain decisions, stage outcomes and human-review needs.
A failed run can produce a valid bundle; integrity does not imply passing gates.

```text
manifest.json        SHA-256 of every other declared published file
run.json             immutable run record (schema_version = 2)
REVIEW.html          outstanding human work, observed checklist topics and facts
remediated.<ext>     when remediation guards produced a candidate
source.pdf           when source export completed
remediated.pdf       when candidate export completed
verapdf.xml          parsed validator XML with diagnostic paths redacted and the job named remediated.pdf
diff/                declared rendered difference images
```

The destination must be absent or empty. A temporary sibling publishes with one rename.
Completed artifacts survive later gate failures. Unsafe destinations or publication failures
can prevent publication. [Batch](BATCH.md) requires a new output root; item preparation errors
appear only in `batch.json`, without a fabricated run or an item bundle.

## Consume the record

Use the shipped [JSON Schemas](SCHEMAS.md). `run.json` is the sealed ledger with the source
and plan identities, answered decisions, fidelity policy, profile, tool identities, fonts,
fixed stage observations and declared artifact roles. Unknown measurements remain null.
The `run-result` schema describes the command and library projection. Run outcome, the
first failing stage, review questions and advisory identities derive from ledger facts.
Only doctor records contain capability experiments.

The remediation stage records which reviewed decisions ran, each edit's observed outcome,
the schema counts, any guard violations and which questions were unanswered or declined.
Earlier plan answers state intent. The remediation observation records execution, including
when a guard refused the candidate or its materialization failed. It excludes per-edit
diagnostic prose and traces. The review sheet derives its remediation section from these facts.
Unanswered target references follow the plan's decision scope, even when the target is stale.
The source audit and remediation guard share one schema measurement from the captured
pre-edit checkpoint. A separate measurement checks the candidate after edits. The sealed
ledger records each schema observation once. The remediation transition adds the count of
new violations. The new count covers at least the increase over the source count, or all
candidate violations if the source schema was unavailable. Offline verification compares
the source count with its audit findings and the candidate edition with the declaration
in the retained ODF. Source and candidate reports retain each affected member's violation
count and up to eight diagnostic samples. Offline verification checks these projections
against the recorded measurements without running the schema validator again. A skipped
check leaves the candidate counts unmeasured and an unavailable edition is informational.
Concurrent calls on independent documents collect each Relax NG verdict and its diagnostics
together. A native check that fails without diagnostics reports an execution failure.

A candidate can pass the remediation guard while retaining schema warnings from its source.
The strict policy rejects those warnings at candidate audit. The review policy retains them
as advisories that require explicit exceptions before a production artifact is eligible.

The API's `plan_sha256` projection hashes the canonical plan and decisions, fidelity policy, profile, PDF target
and warning policy independently of TOML formatting. The manifest inventories and hashes
all bundle files, including the run and review files. Records have sorted keys and no timestamps. Native PDFs can
still have variable timestamps/IDs. Reported tool versions do not authenticate executables.

When native validation produces a complete report, its completed ledger stage binds the digest
of the exact candidate snapshot sent to veraPDF and the digest of the redacted XML saved in
the bundle. Publication checks those digests against the files it is about to seal. The
verifier checks the retained job's artifact name and size and parses the bounded XML against
the recorded profile, tool version and native exit without rerunning veraPDF. For each failed
rule it also checks the specification, clause, test number and failed-check count against
the stored finding in report order. Finding messages, sample contexts and sample check
messages are diagnostic text that may be bounded and redacted in each representation.
The verifier checks the bytes of both files through the manifest and compares the
structured rule fields across them. Establishing origin requires independent provenance.
Every failed rule needs a specification, clause, positive test number and positive
failed-check total. The total must cover all emitted failed checks and can exceed
the sample shown by veraPDF.

A stage executes when its declared inputs exist. Candidate findings do not block its PDF
export; validator failure does not block fidelity. A source audit that cannot establish
readability supplies no remediation/export input. A refused candidate is never exported.

## Verification and distribution

Exit 0 from verification means the selected inspection completed successfully. A sealed
bundle can pass verification when its recorded gates block distribution or review is
still incomplete. An invalid attachment or detached review, modified files, and inconsistent
run artifacts fail verification. A valid detached rejection blocks distribution.

Automate distribution decisions against the `disposition` field. Only `eligible` records
the tested policy's approval for those exact bytes. Distribution remains an operator
decision. The sealed candidate is evidence even when review is pending or rejected.
Native Writer table tracing stays unqualified where the PDF lacks independently identifiable
cell text and an explicit header association. The review sheet requires a separate answer
for unresolved semantic observations.

## Contextual review and trace scope

Review IDs include the artifact role and, where applicable, the finding, contrast or semantic
occurrence. A review names the complete set of IDs from verification. Measured contrast below
the applicable WCAG minimum is an advisory observation. An unmeasured area still requires
human review. Standalone PDF audits expose bounded contrast and shared structure observations
alongside a separate validator report when a target is selected.

Writer figure and link traces preserve independently matched source and candidate locations,
expected and observed values, PDF object numbers, and the identity and source fingerprint of
any associated reviewed decision. A matching unchanged observation remains distinct from a
reviewed change that survived. A missing, ambiguous or unmeasured trace has its own PDF
review question.

Writer table tracing is an explicitly unqualified native subset. Tables need a unique match
on the bounded source grid and explicit cell ActualText in the PDF, plus header association
evidence. Ordinary Writer exports that omit cell ActualText prompt a case-specific review
even when the validator accepts the PDF.

## Privacy

Diagnostic artifacts redact known source/capture/work/output/profile locations and other
local directories before JSON/XML serialization and HTML escaping. Validator XML is a
redacted diagnostic report, not a raw-byte transcript. Original report bytes are parsed
without replacement decoding. In-memory diagnostics are not universally path-free.
Review sheets display dynamic names, metadata, findings and diagnostics as literal HTML
text after redaction; authored HTML, images and links do not become active review content.
ODF/PDF/image payloads and authored wording/references can retain private content. Treat
bundles with the source's confidentiality; do not attach private bundles to public issues.

## Source capture

Every use case captures each source once in a private temporary directory, never beside
the user's file. Its digest, original identity and opened document are reused. Aliases
resolve first; the opened descriptor must match the selected device/inode. Nonregular or
substituted files refuse before reading. POSIX uses anti-symlink open where available;
Windows also checks descriptor identity.

Capture permits at most 256 MiB of physical bytes, checked before/during copy, separately
from ZIP's declared-uncompressed budget. Changes to size/mtime during capture refuse.
Owned partial files are removed on failure/interruption. Source directories need no write
access. Original input bytes are not themselves a declared evidence artifact.

Source and ancestor namespaces must remain stable during selection. Capture does not fetch
or rewrite dependencies or isolate the network. Private native export refuses filename/path
fields and relative hyperlink destinations, including XML-base cases. Use absolute link
destinations or source-only inspection/remediation. See
[native context](ACCESSIBILITY.md#native-document-context-and-declared-dependencies).

## Verify recorded files

```sh
uv run --no-sync odfa11y verify-evidence evidence
```

The manifest has exactly `{"bundle_version": 1, "files": {…}}`, with normalized relative
paths and 64-hex digests. Missing, modified, unlisted, unsafe, linked or special files produce
status 2. Only root `manifest.json` is exempt; nested manifests are ordinary data.
Listed components are traversed without following links outside the bundle.

The verifier checks file hashes, the version 2 run schema, stage order and required
artifacts independently. A matching manifest cannot stand in for a missing run record,
candidate, rendered PDF or validator report that the recorded stages require.
Verify a stable directory whose ancestors cannot be replaced during inspection.
Authenticity requires an external trusted identity and integrity anchor. Native rendering is compared
within a run; cross-machine pixel identity is not claimed.

Run records carry the typed ODF detection result in `document`, including its layout and
structured kind/family. Captured identity is recorded separately as `source_name` and `source_sha256`.

## Record the review of a publication

Open the actual PDF using the reader and assistive technology combination you are
evaluating. Use `REVIEW.html` to identify review topics and inspect the stage results.
The JSON output of `odfa11y verify-evidence evidence --format json` lists the exact
`manifest_sha256`, `artifact_sha256`, `review_policy` and question identifiers.

Regenerate evidence from the original source when verification refuses its run
contract. Use a fresh output directory and record a new detached review against the
new bundle. When verification only refuses the detached review contract, record a
new review against the verified current bundle using the current review schema.

Generic graphic alternatives and link labels can trigger wording review. Writer
excerpts include nearby prose on either side of the occurrence, up to 118 Unicode
code points per side including any truncation marker. Excerpts keep graphemes whole
and omit link labels and graphic content. Adjacent prose may establish link purpose.

Each artifact has individual questions for its first 64 contextual findings in report
order. Additional findings are grouped by rule, with up to eight groups per artifact.
Each artifact independently gets up to 64 individual contrast questions and one
group for further below-minimum and unmeasured observations. Observations that meet
their minimum do not require a contrast answer.

Open a group's **Show observations** disclosure in `REVIEW.html` to read its redacted,
numbered observations. The disclosure supports Tab and Enter or Space. Review every
listed occurrence before accepting its single group answer. For machine readers,
the positions are one-based in the stage report's `findings` list or in the
`text-contrast` fact's `contrast` list, including any measured passes in the numbering.
The source, candidate and PDF reports are in the `audit-source`, `audit-remediated`
and `audit-pdf` stages respectively.

Save a separate JSON file outside the bundle. This is the [review schema](../src/odfa11y/schemas/review.schema.json).
The example digests and question list below are illustrative. Use the actual digests and
supply an answer for every listed question.

```json
{
  "schema_version": 1,
  "manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "artifact_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "policy": "production-1",
  "reviewer": "Alex Example",
  "reviewed_at": "2026-12-29T12:00:00Z",
  "decision": "approve",
  "rationale": "Recorded reader, assistive technology and observed results.",
  "answers": {"pdf.usability": "accept"},
  "contract": "artifact-review-2026-12-schema-diagnostics",
  "exceptions": {}
}
```

```sh
odfa11y verify-evidence evidence --review review.json
```

Eligibility requires passing production stages and a valid bound approval.
A rejection blocks distribution. Missing review or production evidence leaves the
disposition incomplete. File integrity and review binding are reported separately.
A reviewer name is a declaration. Distribution remains an operator action.

The publisher and verifier both accept a maximum of 32 MiB for `run.json`. This
limit counts the redacted UTF-8 bytes, including formatting and the last newline.
An oversized record fails with `evidence-size-exceeded` before the bundle is sealed.
Use smaller independently reviewed source documents to produce evidence.

The verify output lists admissible advisory occurrences when the warning policy allows them.
Under the review policy, an approval requires a nonblank rationale keyed by each listed
occurrence in the detached record. The original observation and effective policy stay in
evidence. The strict policy blocks on warning findings and does not accept review exceptions.

For a separate private forensic copy, a production run can use
`--private-validator-report /private/directory/report.xml`. Create and restrict that directory
before the run. The file is created exclusively, with owner-only permissions on POSIX. The
shareable bundle still contains the redacted validator report.

The bundle commits before the private file is written. If the private report is unavailable
or its write fails after the commit, the CLI exits 3 and identifies the sealed evidence and its
original exit status separately from the command verdict. JSON uses the
[run-output-failure schema](../src/odfa11y/schemas/run-output-failure.schema.json).
The Python API raises `PrivateValidatorReportError` with the original `RunRecord` and the
structured `outcome`. Keep using the sealed evidence for verification and review.
To obtain a new private report, run production again with a fresh evidence directory and a
fresh private destination. Any new detached review must bind to its own evidence.

An outside validator report remains a detached attachment. Pass
`--external-validator declaration.json report.txt` to verification with a named report and a
version 1 declaration containing the manifest digest, PDF digest, report digest, tool label,
scope and privacy description. This check binds the supplied report bytes to the declared
publication. It does not replace the required veraPDF stage.
