# Application API

Import `odfa11y` for in-process document and evidence operations. Use-case results have `as_dict()` and a typed
`outcome_kind`. The CLI owns its numeric process exit mapping. Core calls produce
no terminal output, and importing the root does not import the CLI. Preparation and
execution can raise the documented [outcome kinds](GLOSSARY.md#outcomekind).

```python
import odfa11y as api

checks = api.audit(["original.odt"], schema=True)
questions = api.plan("original.odt")
# Review questions.template and save answered fields in plan.toml.
record = api.run("original.odt", "plan.toml", "evidence", profile=api.Profile.PDF)
integrity = api.verify_evidence("evidence")
```

| Use case | Result |
| --- | --- |
| `audit` | `AuditResult`: input reports, failures, plannability and combined acceptance. |
| `plan` | `PlanResult`: source report and an optional bound unanswered template. |
| `remediate` | `RemediationResult`: outcomes, predictions, violations, schema and publication state. |
| `export` | `ExportResult`: published PDF; validation remains a separate request. |
| `compare` | `ComparisonResult`: fidelity report, strict flag and effective acceptance. |
| `run` | `RunRecord`: profile, typed stage outcomes, decisions and established facts. |
| `batch` | `BatchRecord`: recorded profile, item outcomes, pending and remaining IDs, and evidence references. |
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
The CLI places this record inside the [CLI envelope](CLI.md). Each input retains completed
reports through later failures and exposes core-owned `plannable`. Progress observers receive
fixed steps and terminal states, with batch item IDs. Run and batch expose bounded
`progress_failures` for ordinary callback exceptions. Delivery faults leave assurance
and committed evidence intact. `SealedRunInterruption` identifies an actual interruption
after a primary run committed.

For SARIF, pass `SarifOptions(source_root)` to `audit(..., sarif=options)` or
`compare(..., sarif=options)`, then render `result.as_sarif()`. This preflights identities
before work and refuses partial logs. `render_json` and `render_sarif` are machine renderers;
text and terminal escaping belong to the CLI. See [SARIF](SARIF.md).

`registered_kinds()` provides typed answer constructors. Build `Decision(kind, target, answer)`
and a source-bound `Plan.for_source`; target decisions require the current domain binding.
`plan(source, destination=path)` writes a new source-bound plan.
`check_plan(source, reviewed)` compiles the reviewed answers without applying them. [Executable examples](../tools/core_examples.py) use this root surface and qualify
an installed wheel outside the checkout. Low-level model/native calls leave guard policy,
publication and native isolation to their caller.
