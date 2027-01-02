# Application API

Import `odfa11y.api` for in-process document and evidence operations. Use-case results have `as_dict()` and a typed
`outcome_kind`. The CLI owns its numeric process exit mapping. Core calls produce no
terminal output. Preparation and execution can raise `OdfA11yError` with a typed outcome.
Completed calls return the use case's result, including independently observed failures.
See the [outcome kinds](GLOSSARY.md#outcomekind).

```python
from odfa11y import api

checks = api.audit(["original.odt"], schema=True)
questions = api.plan("original.odt")
# Review questions.template and save answered fields in plan.toml.
record = api.run("original.odt", "plan.toml", "evidence", profile=api.Profile.PDF)
integrity = api.verify_evidence("evidence")
```

| Use case | Result |
| --- | --- |
| `audit` | `AuditResult`: input reports, check applicability, failures, plannability and interruption observations. |
| `plan` | `PlanResult`: source report and an optional bound unanswered template. |
| `preview_remediation`, `publish_remediation` | `RemediationResult`: edit outcomes, findings, preservation guards and publication state. |
| `export` | `ExportResult`: published PDF; validation remains a separate request. |
| `compare` | `ComparisonResult`: fidelity report, inspection outcome, and requested representation state. |
| `run` | `RunRecord`: profile, typed stage outcomes, decisions and established facts. |
| `batch` | `BatchRecord`: live item observations, unmeasured IDs, recovery, cleanup failure and evidence references. |
| `verify_evidence` | `VerificationResult`: bundle integrity, record format, completeness, review binding and disposition. |
| `prepare_review`, `finalize_review`, `prepare_attachment` | `OutputReceipt`: detached file destination, media type and publication state. |
| `doctor` | `DoctorResult`: tool identities, scoped measurements and unavailable operations. |

`Tools` selects LibreOffice, veraPDF and the per-native-call timeout. When a tool is
required, a bare string selects a command on PATH. Use an explicit path string or
a `Path` object to select a file. The production profile requires independent validation.
`WarningPolicy.STRICT` rejects warnings independently of the selected profile.
Injected `NativeTools` identity callables receive `timeout` and `env` as keyword
arguments. The provided environment carries the same captured locale as native execution.

Recognizable ODF containers with unsupported media types retain package/structure findings;
planning and edits remain unavailable. Unrelated inputs are refused.

`AuditResult.as_dict()` contains an `inputs` array, for one or several sources.
The [CLI envelope](CLI.md) owns the single invocation outcome and carries the distinct
inspection facts in its payload. Each input retains completed
reports through later failures and exposes core-owned `plannable`. An interrupted audit
identifies any unmeasured input paths in `unmeasured_inputs` and records its inspection
stop in `interruption`. See [the audit schema](SCHEMAS.md). Progress observers receive
fixed steps and terminal states, with batch item IDs. Run and batch expose bounded
`progress_failures` for ordinary callback exceptions. Delivery faults leave assurance
and committed evidence intact. `SealedRunInterruption` identifies an actual interruption
after a primary run committed.

For SARIF, give `audit` or `compare` a `SarifRequest` with the source root. Add a
`FileTarget` for a named output, or read the prepared `representation.payload` bytes
for in-memory delivery. The result retains the inspection, representation failure and
any publication receipt separately. See [SARIF](SARIF.md).

`registered_kinds()` provides typed answer constructors. Build `Decision(kind, target, answer)`
and a source-bound `Plan.for_source`; target decisions require the current domain binding.
`plan(source, output=FileTarget(path))` writes a new source-bound plan.
`check_plan(source, reviewed)` compiles the reviewed answers without applying them. [Executable examples](../tools/core_examples.py) use this facade and qualify
an installed wheel outside the checkout. Low-level model/native calls leave guard policy,
publication and native isolation to their caller.

`BatchRecord.schema_version` and `BatchRecord.as_dict()` both identify the live
version 4 result. Read `BatchRecord.summary` for the typed
[`BatchSummary`](BATCH.md#current-batch-manifest-and-recovery) that the invocation
committed or confirmed current. Its identity comes from the established journal,
and its item fields are the durable checkpoint facts in `batch.json`.
A post-commit failure retains the typed snapshot for that write, including
the running snapshot when startup stops. A failed final write exposes no
summary if it did not commit. The durable running checkpoint can remain on disk.
Blocked resumes and incomplete checkpoint scans also return `None`.
