# Command reference

Generated from the CLI parser and core outcome vocabulary.
Use `odfa11y COMMAND --help` for executable examples.
Only the first token may select `--json`. Use `--` before literal option-like paths.
Machine stdout is one UTF-8 envelope. A closed or failed stream can prevent delivery.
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

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `review` | 1 | yes |  | Source-bound plan to check. |

### plan diff

Compare two sets of explicit plan answers.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `before` | 1 | yes |  | First current-format plan. |
| `after` | 1 | yes |  | Second current-format plan. |

### plan format

Render a current-format plan canonically.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `review` | 1 | yes |  | Current-format plan to render. |
| `--output` | 1 | yes |  | Write to FILE, or use - for raw TOML stdout. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |

## remediate

Apply reviewed answers under preservation and schema guards.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `destination` | 1 | yes |  | Output file, distinct from the source. |
| `--plan` | 1 | yes |  | TOML plan with reviewed answers and a fidelity policy. |
| `--dry-run` | 0 | no | False | Preview without writing output. |
| `--replace` | 0 | no | False | Atomically replace an existing regular output file. |

## export

Publish a guarded native PDF export.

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

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `source` | 1 | yes |  | Input document. |
| `--plan` | 1 | yes |  | TOML plan with reviewed answers and a fidelity policy. |
| `--output-dir` | 1 | yes |  | Evidence output directory. |
| `--config` | 1 | no |  | Read a named workflow TOML file. |
| `--profile` | 1 | no | choices: source, pdf, production | Workflow depth (default: pdf). source — Inspect and remediate the OpenDocument source without native export. pdf — Inspect source, native PDF export and fidelity without requiring veraPDF. production — Include independent PDF validation for publication evidence. |
| `--warning-policy` | 1 | no | choices: review, strict | Advisory warning treatment. |
| `--pdf-target` | 1 | no | choices: ua1, ua2, wt1a, wt1r | Requested PDF conformance target. |
| `--quiet` | 0 | no | False | Suppress progress updates. |
| `--wall-time` | 1 | no |  | Wall-time budget in seconds. |
| `--evidence-bytes` | 1 | no |  | Maximum retained evidence bytes. |
| `--soffice` | 1 | no |  | LibreOffice executable (default: PATH). |
| `--verapdf` | 1 | no |  | veraPDF executable (default: PATH). |
| `--timeout` | 1 | no |  | Seconds per native call (default: 120). |
| `--private-validator-report` | 1 | no |  | Retain raw XML separately. |

## batch

Execute batch items, preview answers or generate plans. Workflow settings and resume apply only to batch execution.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `batch_file` | 1 | yes |  | Batch file listing document IDs, source paths and plans. |
| `--output-dir` | 1 | no |  | Evidence output directory. |
| `--dry-run` | 0 | no | False | Preview without writing output. |
| `--generate-plans` | 0 | no | False | Prepare unanswered plans only. |
| `--config` | 1 | no |  | Read a named workflow TOML file. |
| `--profile` | 1 | no | choices: source, pdf, production | Workflow depth (default: pdf). source — Inspect and remediate the OpenDocument source without native export. pdf — Inspect source, native PDF export and fidelity without requiring veraPDF. production — Include independent PDF validation for publication evidence. |
| `--warning-policy` | 1 | no | choices: review, strict | Advisory warning treatment. |
| `--pdf-target` | 1 | no | choices: ua1, ua2, wt1a, wt1r | Requested PDF conformance target. |
| `--quiet` | 0 | no |  | Suppress progress updates. |
| `--wall-time` | 1 | no |  | Wall-time budget in seconds. |
| `--evidence-bytes` | 1 | no |  | Maximum retained evidence bytes. |
| `--soffice` | 1 | no |  | LibreOffice executable (default: PATH). |
| `--verapdf` | 1 | no |  | veraPDF executable (default: PATH). |
| `--timeout` | 1 | no |  | Seconds per native call (default: 120). |
| `--resume` | 0 | no |  | Resume a matching batch journal. |

## evidence

Verify and review a sealed evidence bundle.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### evidence verify

Inspect bundle integrity, review and distribution disposition.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  | Evidence bundle directory. |
| `--review` | 1 | no |  | Evaluate a detached final review. |
| `--external-validator` | 2 | no |  | Inspect a detached report binding. |

### evidence prepare-review

Prepare an unanswered review draft.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  |  |
| `--output` | 1 | yes |  |  |

### evidence finalize-review

Validate a draft and write a detached final decision.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  |  |
| `draft` | 1 | yes |  |  |
| `--output` | 1 | yes |  |  |

### evidence prepare-attachment

Bind an external report to an exact candidate PDF.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `directory` | 1 | yes |  |  |
| `report` | 1 | yes |  |  |
| `--tool` | 1 | yes |  |  |
| `--scope` | 1 | yes |  |  |
| `--privacy` | 1 | yes |  |  |
| `--output` | 1 | yes |  |  |

## example

Use the bundled first-run source.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |

### example copy

Copy the bundled Writer example to a fresh file.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `destination` | 1 | yes |  |  |

## doctor

Measure native tool identities and scoped capability experiments.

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

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `--config` | 1 | no |  | Read a named workflow TOML file. |
| `--profile` | 1 | no | choices: source, pdf, production | Workflow depth (default: pdf). source — Inspect and remediate the OpenDocument source without native export. pdf — Inspect source, native PDF export and fidelity without requiring veraPDF. production — Include independent PDF validation for publication evidence. |
| `--warning-policy` | 1 | no | choices: review, strict | Advisory warning treatment. |
| `--pdf-target` | 1 | no | choices: ua1, ua2, wt1a, wt1r | Requested PDF conformance target. |
| `--quiet` | 0 | no | False | Suppress progress updates. |
| `--wall-time` | 1 | no |  | Wall-time budget in seconds. |
| `--evidence-bytes` | 1 | no |  | Maximum retained evidence bytes. |
| `--soffice` | 1 | no |  | LibreOffice executable (default: PATH). |
| `--verapdf` | 1 | no |  | veraPDF executable (default: PATH). |
| `--timeout` | 1 | no |  | Seconds per native call (default: 120). |

## explain

Explain a registered audit rule.

| Argument | Values | Required | Default / choices | Help |
| --- | --- | --- | --- | --- |
| `-h, --help` | 0 | no |  | Show this help and exit. |
| `--version` | 0 | no |  | Show version and CLI contract. |
| `rule_id` | 1 | yes |  | Rule identifier from an audit report. |

## Exit statuses

| Code | Outcome |
| --- | --- |
| 0 | Passed |
| 1 | Strict Warnings |
| 2 | Errors |
| 3 | Execution Failure |
| 4 | Usage Error |

Aggregation precedence: **3 > 4 > 2 > 1 > 0**.

A passing dry run can have `publication="preview"`; a refused candidate exits 2.
Execution errors retain status 3; invalid arguments/plans use 4.
