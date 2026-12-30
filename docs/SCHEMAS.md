# JSON Schemas

Draft 2020-12 schemas ship in `odfa11y/schemas`.
Registered facts and decisions are closed vocabularies.

| Interface | Schema version | Schema |
| --- | --- | --- |
| `cli` | 1 | [cli.schema.json](../src/odfa11y/schemas/cli.schema.json) |
| `audit` | 2 | [audit.schema.json](../src/odfa11y/schemas/audit.schema.json) |
| `invocation-failure` | 1 | [invocation-failure.schema.json](../src/odfa11y/schemas/invocation-failure.schema.json) |
| `plan` | 2 | [plan.schema.json](../src/odfa11y/schemas/plan.schema.json) |
| `plan-check` | 1 | [plan-check.schema.json](../src/odfa11y/schemas/plan-check.schema.json) |
| `plan-diff` | 1 | [plan-diff.schema.json](../src/odfa11y/schemas/plan-diff.schema.json) |
| `remediation` | 3 | [remediation.schema.json](../src/odfa11y/schemas/remediation.schema.json) |
| `export` | 3 | [export.schema.json](../src/odfa11y/schemas/export.schema.json) |
| `comparison` | 2 | [comparison.schema.json](../src/odfa11y/schemas/comparison.schema.json) |
| `run` | 2 | [run.schema.json](../src/odfa11y/schemas/run.schema.json) |
| `run-result` | 2 | [run-result.schema.json](../src/odfa11y/schemas/run-result.schema.json) |
| `run-output-failure` | 2 | [run-output-failure.schema.json](../src/odfa11y/schemas/run-output-failure.schema.json) |
| `run-interrupted` | 1 | [run-interrupted.schema.json](../src/odfa11y/schemas/run-interrupted.schema.json) |
| `review` | 2 | [review.schema.json](../src/odfa11y/schemas/review.schema.json) |
| `review-draft` | 1 | [review-draft.schema.json](../src/odfa11y/schemas/review-draft.schema.json) |
| `output-receipt` | 1 | [output-receipt.schema.json](../src/odfa11y/schemas/output-receipt.schema.json) |
| `rule-explanation` | 1 | [rule-explanation.schema.json](../src/odfa11y/schemas/rule-explanation.schema.json) |
| `batch` | 3 | [batch.schema.json](../src/odfa11y/schemas/batch.schema.json) |
| `bulk-plan` | 2 | [bulk-plan.schema.json](../src/odfa11y/schemas/bulk-plan.schema.json) |
| `batch-preview` | 1 | [batch-preview.schema.json](../src/odfa11y/schemas/batch-preview.schema.json) |
| `evidence-verification` | 3 | [evidence-verification.schema.json](../src/odfa11y/schemas/evidence-verification.schema.json) |
| `workflow-settings` | 1 | [workflow-settings.schema.json](../src/odfa11y/schemas/workflow-settings.schema.json) |
| `doctor` | 2 | [doctor.schema.json](../src/odfa11y/schemas/doctor.schema.json) |
| `report` | 1 | [report.schema.json](../src/odfa11y/schemas/report.schema.json) |
| `plan-file` | 2 | [plan-file.schema.json](../src/odfa11y/schemas/plan-file.schema.json) |

The `audit` result always contains an `inputs` array; each input retains its reports.
The `comparison` result contains its report, strict flag and typed outcome.
The installed CLI wraps application records in the closed CLI envelope.
Resolve its references from the installed schemas by their declared IDs.
The `plan` result contains the source report and optional unanswered TOML template.
The `plan-file` schema describes parsed TOML; its header owns `schema_version`.
See [application API](API.md) and [evidence](EVIDENCE.md).
