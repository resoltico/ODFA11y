# JSON Schemas

Draft 2020-12 schemas ship in `odfa11y/schemas`.
Registered facts and decisions are closed vocabularies.

| Interface | Schema version | Schema |
| --- | --- | --- |
| `cli` | 3 | [cli.schema.json](../src/odfa11y/schemas/cli.schema.json) |
| `cli-version` | 1 | [cli-version.schema.json](../src/odfa11y/schemas/cli-version.schema.json) |
| `audit` | 4 | [audit.schema.json](../src/odfa11y/schemas/audit.schema.json) |
| `invocation-failure` | 4 | [invocation-failure.schema.json](../src/odfa11y/schemas/invocation-failure.schema.json) |
| `plan` | 3 | [plan.schema.json](../src/odfa11y/schemas/plan.schema.json) |
| `plan-check` | 1 | [plan-check.schema.json](../src/odfa11y/schemas/plan-check.schema.json) |
| `plan-format` | 1 | [plan-format.schema.json](../src/odfa11y/schemas/plan-format.schema.json) |
| `plan-diff` | 1 | [plan-diff.schema.json](../src/odfa11y/schemas/plan-diff.schema.json) |
| `remediation` | 4 | [remediation.schema.json](../src/odfa11y/schemas/remediation.schema.json) |
| `export` | 3 | [export.schema.json](../src/odfa11y/schemas/export.schema.json) |
| `comparison` | 4 | [comparison.schema.json](../src/odfa11y/schemas/comparison.schema.json) |
| `run` | 2 | [run.schema.json](../src/odfa11y/schemas/run.schema.json) |
| `run-result` | 3 | [run-result.schema.json](../src/odfa11y/schemas/run-result.schema.json) |
| `run-output-failure` | 3 | [run-output-failure.schema.json](../src/odfa11y/schemas/run-output-failure.schema.json) |
| `run-interrupted` | 1 | [run-interrupted.schema.json](../src/odfa11y/schemas/run-interrupted.schema.json) |
| `review` | 2 | [review.schema.json](../src/odfa11y/schemas/review.schema.json) |
| `review-draft` | 1 | [review-draft.schema.json](../src/odfa11y/schemas/review-draft.schema.json) |
| `output-receipt` | 1 | [output-receipt.schema.json](../src/odfa11y/schemas/output-receipt.schema.json) |
| `rule-explanation` | 1 | [rule-explanation.schema.json](../src/odfa11y/schemas/rule-explanation.schema.json) |
| `batch` | 4 | [batch.schema.json](../src/odfa11y/schemas/batch.schema.json) |
| `batch-result` | 4 | [batch-result.schema.json](../src/odfa11y/schemas/batch-result.schema.json) |
| `bulk-plan` | 2 | [bulk-plan.schema.json](../src/odfa11y/schemas/bulk-plan.schema.json) |
| `batch-preview` | 1 | [batch-preview.schema.json](../src/odfa11y/schemas/batch-preview.schema.json) |
| `evidence-verification` | 6 | [evidence-verification.schema.json](../src/odfa11y/schemas/evidence-verification.schema.json) |
| `workflow-settings` | 3 | [workflow-settings.schema.json](../src/odfa11y/schemas/workflow-settings.schema.json) |
| `doctor` | 2 | [doctor.schema.json](../src/odfa11y/schemas/doctor.schema.json) |
| `report` | 1 | [report.schema.json](../src/odfa11y/schemas/report.schema.json) |
| `plan-file` | 2 | [plan-file.schema.json](../src/odfa11y/schemas/plan-file.schema.json) |

Audit v4 retains observed reports in `inputs`, including a built-in PDF report
whose validator was interrupted. `unmeasured_inputs` gives the remaining operand paths.
`interruption` describes an inspection stop. A SARIF-only stop belongs to the
independent representation, whose named output stays unpublished.
The `comparison` result retains inspection and requested representation facts.
The CLI envelope carries the invocation outcome and a command-specific payload.
Successful version discovery uses its own schema. Capability names and revision markers may evolve without changing discovery.
Clients check support for their chosen feature and validate its exact result contract.

| Feature | Current marker | Result contract |
| --- | --- | --- |
| Audit JSON | `audit-result/4` | `cli.schema.json`, audit payload |
| Batch | `batch-result/4` | `batch-result.schema.json` |
| Detached evidence | `detached-evidence/4` | `evidence-verification.schema.json` and [detached records](EVIDENCE.md) |
| Raw SARIF | `sarif-stdout/2` | SARIF 2.1.0 and the [ODFA11y projection](SARIF.md) |

Resolve its references from the installed schemas by their declared IDs.
The `plan` result carries the source report and the requested TOML representation.
The `plan-file` schema describes parsed TOML; its header owns `schema_version`.
See [application API](API.md) and [evidence](EVIDENCE.md).
