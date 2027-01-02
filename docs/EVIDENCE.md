# Evidence bundles

Use `run --output-dir DIR` to save the run's files together in an evidence bundle.
Open `REVIEW.html` in your browser to see the run summary, available files, and
next step. A run can save useful evidence even when a check blocks distribution.
Keep the bundle together and write reviews or other new records outside it.

```text
manifest.json        SHA-256 of every other declared published file
run.json             immutable run record (schema_version = 2)
REVIEW.html          recorded run evidence, exact checklist obligations and next action
remediated.<ext>     when remediation guards produced a candidate
source.pdf           when source export completed
remediated.pdf       when candidate export completed
verapdf.xml          parsed validator XML with diagnostic paths redacted and the job named remediated.pdf
diff/                declared rendered difference images
```

Choose an absent or empty destination directory. ODFA11y stages the files next to it
and publishes them together in one rename. Completed artifacts survive later gate failures.
Unsafe destinations or write failures can prevent publication. [Batch](BATCH.md) requires
a new output root. If preparation fails for an item, its error appears in the live batch
result and, when written, `batch.json`. The item has no run record or evidence bundle.

## Verification and distribution

Start with the bundle's own files:

```sh
odfa11y evidence verify evidence
```

`REVIEW.html` shows readiness as recorded during the run. A bundle ready for detached
review has passed the required production checks and needs a human decision.
A blocked or incomplete run shows a reference checklist and a next step.

The verifier checks the current files and any review or attachment you explicitly
select. **Check the distribution disposition before sharing a candidate PDF.**

| Disposition | What it means |
| --- | --- |
| `eligible` | Required production checks, a valid approval bound to this PDF, and checks on any selected attachment have passed. Distribution is your decision. |
| `blocked` | An automated check blocked distribution, or the reviewer rejected this PDF. Follow the reported next step. |
| `incomplete` | Required evidence or an approval is missing, or selected records failed verification. Follow the reported reason and next step. |

Exit 0 means the selected inspection passed. An intact bundle can still have a
`blocked` or `incomplete` distribution disposition. Modified files, inconsistent
artifacts, and invalid selected reviews or attachments fail verification. A valid
detached rejection also exits 2. In JSON, check `disposition` for the decision and
`recorded_readiness` for the run's original assessment.

## Consume the record

Use the shipped [JSON Schemas](SCHEMAS.md). `run.json` is the sealed ledger with the source
and plan identities, answered decisions, fidelity policy, profile, tool identities, fonts,
fixed stage observations and declared artifact roles. Unknown measurements remain null.
The `run-result` schema describes the command and library projection. Run outcome, the
first failing stage, review questions and advisory identities derive from ledger facts.
Completed stages can have an accepted, blocked or unmeasured gate. In particular,
a source audit can complete with findings without evaluating the candidate acceptance gate.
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
In the offline report, each stage heading groups its completion, gate and recorded detail.

## Contextual review and trace scope

Review IDs include the artifact role and, where applicable, the finding, contrast or semantic
occurrence. An approval accounts for the complete required set of IDs from verification.
Measured contrast below the applicable WCAG minimum is an advisory observation. An unmeasured
area still requires human review. Standalone PDF audits expose bounded contrast and shared
structure observations alongside a separate validator report when a target is selected.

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

When verification reports “A detached review of the exact candidate PDF is required,”
the production bundle is ready for human review. Open the candidate PDF using the reader
and assistive technology you are evaluating.
Use **Human checklist** in `REVIEW.html` to find the required tasks and any warning
exceptions. A run that cannot start review instead shows **Checklist reference**,
which keeps the question and warning IDs visible while you resolve the reported problem.

Create a draft outside the evidence directory. Choose a filename that does not
already exist:

```sh
odfa11y evidence prepare-review evidence --output draft.json
```

Open `draft.json` in a text editor. Keep the generated IDs, file hashes, and
other generated fields. Edit these values in the draft you have:

| Field | What to enter |
| --- | --- |
| `reviewer` | Your name as a nonblank JSON string. This is a declaration of identity. |
| `reviewed_at` | The actual review time in UTC, for example `"2027-01-02T14:30:00Z"`. |
| `decision` | `"approve"` when you can accept all required observations, or `"reject"` when your review identifies a reason to block distribution. |
| `rationale` | A nonblank explanation of the decision, including the decisive issue for a rejection. |
| `answers` | Replace `null` with `"accept"` for every required question to approve. When rejecting, record only the answers you assessed as `"accept"` or `"reject"` and leave the rest as `null`. |
| `exceptions` | For approval, replace each `null` with a nonblank explanation of why you accept that exact warning. Follow its link in the checklist to inspect the finding. For rejection, you may leave these values as `null`. |

Under the review warning policy, each required exception belongs to one finding
occurrence. The strict policy blocks warnings at the applicable gate and disallows
review exceptions. Unanswered entries are excluded from a final rejection.

Finalize the draft to a new file outside the bundle and verify the result:

```sh
odfa11y evidence finalize-review evidence draft.json --output review.json
odfa11y evidence verify evidence --review review.json
```

The [verification result](#verification-and-distribution) determines the current
disposition for the exact PDF. The sealed report remains a record of the run and its
original checklist. Use `--review review.json` each time you want to verify that review.

### Draft and review formats

The UTF-8 draft is indented with each answer and exception on its own line.
Preparation checks that the initial and minimally completed drafts each fit 8 MiB
and that the minimally completed final decision fits 512 KiB. Finalization measures
the actual edited UTF-8 file, including its line endings, before checking the
decision against the bundle's current facts and digests. The
[draft](../src/odfa11y/schemas/review-draft.schema.json) and
[final review](../src/odfa11y/schemas/review.schema.json) have separate contracts.

`odfa11y --json evidence verify evidence` carries a verification payload with exact
manifest and PDF digests, the review policy, stable question and advisory references,
required exception IDs, and grouped occurrence context. It separates recorded readiness
from current disposition and provides a reason code and permitted recovery action.
Both detached writing steps refuse an occupied destination.

Regenerate evidence from the original source if verification refuses the run
contract. Use a fresh output directory and prepare a new detached review against
that bundle. If only a detached review contract is refused, prepare a fresh draft
from the verified current bundle and record the decision again.

Generic graphic alternatives and link labels can trigger wording review. Writer
excerpts include nearby prose on either side of the occurrence, up to 118 Unicode
code points per side including any truncation marker. Excerpts keep graphemes whole
and omit link labels and graphic content. Adjacent prose may establish link purpose.

Each artifact has individual questions for its first 64 contextual findings in report
order. Additional findings are grouped by rule, with up to eight groups per artifact.
Each artifact independently gets up to 64 individual contrast questions and one
group for further below-minimum and unmeasured observations. Observations that meet
their minimum do not require a contrast answer.

Read every numbered occurrence before accepting its group answer. Mandatory review
questions, required warning exceptions and grouped observations appear in the report's
main flow and in print. Each required exception links to the exact finding occurrence
and requires a written rationale.
For machine readers, positions are one-based in the stage report's `findings` list
or the `text-contrast` fact's `contrast` list, including any measured contrast passes.
The source, candidate and PDF reports are in the `audit-source`, `audit-remediated`
and `audit-pdf` stages respectively.

## Evidence limits and private validator output

The publisher and verifier both accept a maximum of 32 MiB for `run.json`. This
limit counts the redacted UTF-8 bytes, including formatting and the last newline.
An oversized record fails with `evidence-size-exceeded` before the bundle is sealed.
Use smaller independently reviewed source documents to produce evidence.

For a separate private forensic copy, a production run can use
`--private-validator-report /private/directory/report.xml`. Create and restrict that directory
before the run. The file is created exclusively, with owner-only permissions on POSIX. The
shareable bundle still contains the redacted validator report.

If the evidence directory was committed but its parent directory could not be
synced, the command reports its committed location and exits 3. Verify that
location before retrying.

The bundle commits before the private file is written. If the private report is unavailable
or its write fails after the commit, the CLI exits 3 and identifies the sealed evidence and its
original exit status separately from the command verdict. JSON uses the
[run-output-failure schema](../src/odfa11y/schemas/run-output-failure.schema.json).
The Python API raises `PrivateValidatorReportError` with the original `RunRecord` and the
structured `outcome`. Keep using the sealed evidence for verification and review.
To obtain a new private report, run production again with a fresh evidence directory and a
fresh private destination. Any new detached review must bind to its own evidence.

## Attach an independent validator report

An outside validator report can be bound as a detached attachment:

```sh
odfa11y evidence prepare-attachment evidence report.txt --tool PAC \
  --scope "Manual inspection of the candidate PDF" --privacy "Reviewed for disclosure" \
  --output declaration.json
odfa11y evidence verify evidence --review review.json --external-validator declaration.json report.txt
```

The version 1 declaration records the manifest, PDF and report digests and the
operator's tool, scope and privacy statements. Verification evaluates the attachment
binding and detached review independently. The verification result identifies the
primary blocker and its next action. When a bound review fails assessment, finalization
and verification report all assessor field problems and the same exact identifier differences
in one response. Binding verifies
the selected manifest and candidate PDF. Assessment separately checks the reviewer, UTC
timestamp, rationale and recorded answers. Human output
shows a bounded sample. Machine output carries the typed differences. An attachment neither evaluates the
report's content nor establishes the native validation stage or human approval.
