# Command reference

Generated from the CLI parser and core outcome vocabulary.
Use `odfa11y COMMAND --help` for executable examples.
Use `odfa11y --json COMMAND --help` for the command descriptor.
The descriptor gives operand and flag IDs, arity, requiredness, choices, output modes and the payload schema reference.
Only the first token may select `--json`. Use `--` before literal option-like paths.
Successful `odfa11y --json --version` uses discovery schema 1.
It advertises CLI family `odfa11y-cli/4`; command responses retain envelope schema 3.
Validate discovery, then require the CLI family and the capability marker for the operation you will invoke.
Machine stdout is one UTF-8 frame. A closed or failed stream can prevent delivery.
Result and internal-failure frames report publication separately for each output role.
Commit records visibility. Check the output receipt for durability details.
A named output withheld by cancellation is unpublished, even if staging never began.
Verify any committed or unknown output before retrying an internal failure.
Human and raw response failures report known publication facts on stderr when available.
The CLI attempts to deliver at most one response on stdout. An attempt can use multiple writes.
Delivery failure can leave a partial response. The CLI ends the attempt without a replacement.
Interrupted terminal progress can leave a partial line. A separate cancellation notice can still reach usable stderr.
The console adapts terminal delivery only for interactive progress and restores the terminal before the final response.
The console owns terminal encoding for progress and diagnostics. Embedded callers keep ownership of their text streams and of any interrupted write buffer.
Standalone entry points latch Ctrl+C and SIGTERM for cooperative cancellation. On Windows they also accept Ctrl+Break from the console.
Cancellation is observed at safe work, native wait and delivery boundaries. A single library or filesystem call and caller-owned callbacks can take longer.
After confirmed response delivery, a later cooperative stop preserves the exit status.
On POSIX, an invocation-owned worker isolates blocking terminal, pipe and socket writes. It preserves inherited descriptor modes and timers, remains in the CLI job, and lets the CLI handle SIGINT and SIGTERM.
The worker exits on loss of the CLI when it can run. A stopped worker can observe owner death only after the operating system resumes or terminates it.
The worker waits for readiness and sizes FIFO writes using the descriptor's atomic-write limit, with a conservative POSIX minimum when unavailable. A concurrent writer can fill the destination after readiness. A write already in the kernel can complete during suspension or forced termination.
Windows checks for cancellation before and after a synchronous console write. A blocked interactive console can delay Ctrl+C or Ctrl+Break delivery. An in-progress console write can continue once draining resumes.
For automation, redirect stdout and stderr, drain both concurrently, and check response completeness and the process exit status.
Embedded CLI calls use the host's signal handlers.
Help and refusal text can fall back to plain text if layout fails.
A diagnostic layout failure can use plain stderr while ready raw stdout is delivered.
Human audit and compare `--width` applies to results, usage and help once parsed.
Overlong paths wrap for display. Machine payloads retain the original path.
Values: 0 means a flag, 1 one value, + one or more, ? optional, * zero or more.

## Global options

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `--json` | 0 | no | False | Select machine transport as the first token. |

## audit

Inspect ODF or PDF inputs without changing them.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-audit`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `sources` | + | yes |  | One or more input documents. |
| `--schema` | 0 | no | False | Validate ODF against its declared schema. |
| `--pdf-target` | 1 | no | choices: ua1, ua2, wt1a, wt1r | Requested PDF conformance target. |
| `--verapdf` | 1 | no |  | veraPDF executable (default: PATH). |
| `--timeout` | 1 | no | 120.0 | Seconds per native call (default: 120). |
| `--strict` | 0 | no | False | Reject warning findings as well as errors. |
| `--source-root` | 1 | no |  | Confined source root, required for SARIF output. |
| `--sarif` | 1 | no |  | Write SARIF to FILE, or use - for raw stdout. |
| `--details` | 0 | no | False | Include detailed observations. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |
| `--quiet` | 0 | no | False | Suppress progress updates. |
| `--width` | 1 | no |  | Override the terminal display width. |
| `--severity` | 1 | no | choices: error, warning, info | Include this severity in text findings. |
| `--rule` | 1 | no |  | Include this rule in text findings. |
| `--limit` | 1 | no |  | Maximum text finding rows per report. |
| `--group` | 1 | no | choices: severity, rule | Group text findings. |

## plan

Create or check a source-bound plan.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### plan create

Prepare source-bound questions with explicit unanswered states.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-plan-create`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `--output` | 1 | yes |  | Write to FILE, or use - for raw TOML stdout. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |
| `--all` | 0 | no | False | Include optional overrides not raised by findings. |

### plan check

Compile reviewed answers without editing the source.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-plan-check`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `review` | 1 | yes |  | Source-bound plan to check. |

### plan diff

Compare two sets of explicit plan answers.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-plan-diff`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `before` | 1 | yes |  | First current-format plan. |
| `after` | 1 | yes |  | Second current-format plan. |

### plan format

Render a current-format plan canonically.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-plan-format`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `review` | 1 | yes |  | Current-format plan to render. |
| `--output` | 1 | yes |  | Write to FILE, or use - for raw TOML stdout. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |

## remediate

Preview or publish changes under preservation and schema guards.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### remediate preview

Preview the effect of reviewed answers.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-remediate-preview`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `--plan` | 1 | yes |  | TOML plan with reviewed answers and a fidelity policy. |

### remediate publish

Publish a guarded remediation candidate.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-remediate-publish`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `--plan` | 1 | yes |  | TOML plan with reviewed answers and a fidelity policy. |
| `--output` | 1 | yes |  | Output file, distinct from the source. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |

## export

Publish a guarded native PDF export.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-export`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `destination` | 1 | yes |  | Output file, distinct from the source. |
| `--soffice` | 1 | no |  | LibreOffice executable (default: PATH). |
| `--timeout` | 1 | no | 120.0 | Seconds per native call (default: 120). |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |

## compare

Compare source and candidate fidelity under an explicit policy.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-compare`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `candidate` | 1 | yes |  | Candidate document to compare with the source. |
| `--plan` | 1 | no |  | TOML plan with reviewed answers and a fidelity policy. |
| `--diff-dir` | 1 | no |  | Directory for declared difference images. |
| `--soffice` | 1 | no |  | LibreOffice executable (default: PATH). |
| `--timeout` | 1 | no | 120.0 | Seconds per native call (default: 120). |
| `--strict` | 0 | no | False | Reject warning findings as well as errors. |
| `--source-root` | 1 | no |  | Confined source root, required for SARIF output. |
| `--sarif` | 1 | no |  | Write SARIF to FILE, or use - for raw stdout. |
| `--details` | 0 | no | False | Include detailed observations. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |
| `--quiet` | 0 | no | False | Suppress progress updates. |
| `--width` | 1 | no |  | Override the terminal display width. |
| `--severity` | 1 | no | choices: error, warning, info | Include this severity in text findings. |
| `--rule` | 1 | no |  | Include this rule in text findings. |
| `--limit` | 1 | no |  | Maximum text finding rows per report. |
| `--group` | 1 | no | choices: severity, rule | Group text findings. |

## run

Prepare, remediate and retain selected assurance evidence.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-run`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `--plan` | 1 | yes |  | TOML plan with reviewed answers and a fidelity policy. |
| `--output-dir` | 1 | yes |  | Evidence output directory. |
| `--config` | 1 | no |  | Read a named workflow TOML file. |
| `--profile` | 1 | no | pdf; choices: source, pdf, production | Assurance profile. Default: pdf. source: Inspect and remediate the OpenDocument source without native export. pdf: Inspect source, native PDF export and fidelity without requiring veraPDF. production: Include independent PDF validation for publication evidence. |
| `--pdf-target` | 1 | no | ua1; choices: ua1, ua2 | Native PDF target. Default: ua1. source: no native target. pdf: ua1. production: ua1, ua2 (qualification required). |
| `--warning-policy` | 1 | no | review; choices: review, strict | Treatment of candidate warning findings. Default: review. review: Keep warnings as advisory observations for human review. strict: Reject warning findings as well as errors. |
| `--timeout` | 1 | no | 120 | Timeout per native call. Default: 120. |
| `--soffice` | 1 | no |  | LibreOffice executable. |
| `--verapdf` | 1 | no |  | veraPDF executable. |
| `--wall-time` | 1 | no |  | Time budget for the operation. |
| `--evidence-bytes` | 1 | no |  | Byte budget for staged evidence, from 1 to 9007199254740991. |
| `--quiet` | 0 | no | False | Suppress progress updates. |
| `--private-validator-report` | 1 | no |  | Retain raw XML separately. |

## batch

Execute batch items, preview answers or generate plans.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### batch run

Execute batch items and retain a resumable journal.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-batch-run`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `batch_file` | 1 | yes |  | Batch file listing document IDs, source paths and plans. |
| `--output-dir` | 1 | yes |  | Evidence output directory. |
| `--config` | 1 | no |  | Read a named workflow TOML file. |
| `--profile` | 1 | no | pdf; choices: source, pdf, production | Assurance profile. Default: pdf. source: Inspect and remediate the OpenDocument source without native export. pdf: Inspect source, native PDF export and fidelity without requiring veraPDF. production: Include independent PDF validation for publication evidence. |
| `--pdf-target` | 1 | no | ua1; choices: ua1, ua2 | Native PDF target. Default: ua1. source: no native target. pdf: ua1. production: ua1, ua2 (qualification required). |
| `--warning-policy` | 1 | no | review; choices: review, strict | Treatment of candidate warning findings. Default: review. review: Keep warnings as advisory observations for human review. strict: Reject warning findings as well as errors. |
| `--timeout` | 1 | no | 120 | Timeout per native call. Default: 120. |
| `--soffice` | 1 | no |  | LibreOffice executable. |
| `--verapdf` | 1 | no |  | veraPDF executable. |
| `--wall-time` | 1 | no |  | Time budget for the operation. |
| `--evidence-bytes` | 1 | no |  | Byte budget for staged evidence, from 1 to 9007199254740991. |
| `--quiet` | 0 | no | False | Suppress progress updates. |
| `--resume` | 0 | no | False | Resume a matching batch journal. |

### batch preview

Preview batch answers without tool discovery or output.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-batch-preview`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `batch_file` | 1 | yes |  | Batch file listing document IDs, source paths and plans. |

### batch generate-plans

Write unanswered plans without executing the batch.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-batch-generate-plans`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `batch_file` | 1 | yes |  | Batch file listing document IDs, source paths and plans. |
| `--output-dir` | 1 | yes |  | Fresh plan output directory. |

## evidence

Verify and review a sealed evidence bundle.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### evidence verify

Inspect bundle integrity, review and distribution disposition.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-evidence-verify`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  | Evidence bundle directory. |
| `--review` | 1 | no |  | Evaluate a detached final review. |
| `--external-validator` | 2 | no |  | Inspect a detached report binding. |

### evidence prepare-review

Prepare an unanswered review draft.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-evidence-prepare-review`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  | Sealed evidence bundle directory. |
| `--output` | 1 | yes |  | Fresh detached output file. |

### evidence finalize-review

Validate a draft and write a detached final decision.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-evidence-finalize-review`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  | Sealed evidence bundle directory. |
| `draft` | 1 | yes |  | Completed detached review draft. |
| `--output` | 1 | yes |  | Fresh detached output file. |

### evidence prepare-attachment

Bind an external report to an exact candidate PDF.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-evidence-prepare-attachment`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  | Sealed evidence bundle directory. |
| `report` | 1 | yes |  | External validator report to bind. |
| `--tool` | 1 | yes |  | Declared validation tool. |
| `--scope` | 1 | yes |  | Declared scope of inspection. |
| `--privacy` | 1 | yes |  | Declare how report privacy was reviewed. |
| `--output` | 1 | yes |  | Fresh detached output file. |

## example

Use the bundled first-run source.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### example copy

Copy the bundled Writer example to a fresh file.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-example-copy`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `destination` | 1 | yes |  | Fresh Writer example output file. |

## doctor

Measure native tool identities and scoped capability experiments.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-doctor`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `--soffice` | 1 | no |  | LibreOffice executable (default: PATH). |
| `--timeout` | 1 | no | 120.0 | Seconds per native call (default: 120). |
| `--verapdf` | 1 | no |  | veraPDF executable (default: PATH). |

## config

Inspect workflow configuration.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### config show

Show effective workflow settings and their origins.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-config-show`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `--config` | 1 | no |  | Read a named workflow TOML file. |
| `--profile` | 1 | no | pdf; choices: source, pdf, production | Assurance profile. Default: pdf. source: Inspect and remediate the OpenDocument source without native export. pdf: Inspect source, native PDF export and fidelity without requiring veraPDF. production: Include independent PDF validation for publication evidence. |
| `--pdf-target` | 1 | no | ua1; choices: ua1, ua2 | Native PDF target. Default: ua1. source: no native target. pdf: ua1. production: ua1, ua2 (qualification required). |
| `--warning-policy` | 1 | no | review; choices: review, strict | Treatment of candidate warning findings. Default: review. review: Keep warnings as advisory observations for human review. strict: Reject warning findings as well as errors. |
| `--timeout` | 1 | no | 120 | Timeout per native call. Default: 120. |
| `--soffice` | 1 | no |  | LibreOffice executable. |
| `--verapdf` | 1 | no |  | veraPDF executable. |
| `--wall-time` | 1 | no |  | Time budget for the operation. |
| `--evidence-bytes` | 1 | no |  | Byte budget for staged evidence, from 1 to 9007199254740991. |

## explain

Explain a registered audit rule.

Machine result schema: `urn:odfa11y:schema:cli#/$defs/result-explain`.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `rule_id` | 1 | yes |  | Rule identifier from an audit report. |

## Exit statuses

| Code | Outcome | Meaning |
| --- | --- | --- |
| 0 | `passed` | The requested checks completed without findings rejected by the selected policy. |
| 1 | `strict-warnings` | Warnings prevent acceptance under the strict policy. |
| 2 | `errors` | Errors or a document refusal prevent acceptance. |
| 3 | `execution-failure` | A tool or operating-system failure prevented completion. |
| 4 | `usage-error` | The options, plan or output destination prevent the requested invocation. |

Aggregation precedence: **3 > 4 > 2 > 1 > 0**.

A successful remediation preview reports `publication="preview"`. A guard refusal exits 2.
Execution errors retain status 3; invalid arguments/plans use 4.
