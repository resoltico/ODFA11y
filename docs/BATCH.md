# Batch workflows

Give every source its own reviewed [plan](PLAN.md). Paths in `batch.toml` are relative to
that batch file:

```toml
schema_version = 2
contract = "serial-journal-1"

[[documents]]
id = "report"
source = "sources/report.odt"
plan = "plans/report.toml"
```

```sh
odfa11y batch run batch.toml --output-dir batch-evidence --profile pdf
```

The nonempty list requires `id`, `source` and `plan` in each item. IDs are unique
ignoring case, 1–64 ASCII letters/digits/underscores/hyphens and start with a letter/digit.
Windows device names and unsafe/absolute paths refuse on every platform. See the generated
[batch run command](CLI.md#batch-run).

The output root must not exist, even empty or linked. Linked ancestors and inputs inside
the proposed output refuse before creation. Repeated read-only sources and hard-linked
plans are allowed. Startup publishes the new root and its journal identity in a
single exclusive operation. An existing root, including one created by a
concurrent writer, stays in place. Items execute serially with independent
captures and destinations.

`batch.json` records the selected profile, lifecycle, pending and remaining IDs, typed item outcomes,
failures and relative evidence references. A preparation failure appears there alone:
there is no item bundle or fabricated run. Successfully prepared items are ordinary
[runs](EVIDENCE.md), including evidence for later gate failures. A settled run is
`recorded` regardless of its gate outcome. A terminal preparation failure is `refused`.
The strongest
[exit outcome](CLI.md#exit-statuses) wins; failure of one item does not stop the others.

CLI SIGINT/SIGTERM retains completed evidence and reports remaining work.
`pending_ids` describes never-started work. `remaining_ids` also includes started
but unfinished items, such as an interrupted item eligible for resume. Input
preparation failures can refuse the command before initialization starts.
Interruption during initialization reports whether the root committed. A later
interruption or budget expiry retains the stop reason and the work that remains. If the summary cannot be
published, the active result includes the summary failure. The command's publication
observations distinguish batch-root initialization from item evidence and
summary writes. An initialized root can be resumed even if execution did not
reach its first summary. The durable journal is
authoritative after forced termination.

Progress events carry each item ID and fixed inner steps. Progress is interactive text
stderr only. The `--json` envelope carries the batch result and owns the effective outcome. Verify
existing item bundles with `odfa11y evidence verify batch-evidence/report`, then perform their human reviews.

Required native tools and identities resolve once for the selected batch options.
Later items reuse that result, including a tool failure; each item still prepares independently.

Freshly completed Python batch items expose their stage details. Recovered items expose
their durable exit status, failed stage and evidence reference. `batch.json` remains a summary; full run records stay in each item’s evidence bundle.

## Current batch manifest and recovery

Set `schema_version = 2` and `contract = "serial-journal-1"` before the document tables.
Each entry may specify `options = { warning_policy = "strict", timeout = 30 }`.
Those are the only per-item overrides. A timeout applies to native work in the
`pdf` and `production` profiles. A source-profile item that explicitly sets a
timeout is refused. Other items can still complete, and the journal retains the
refusal. Restore a matching manifest and execution context for resume. Start a
fresh batch when an earlier run ignored a timeout that the current profile
refuses.

`odfa11y batch generate-plans manifest.toml --output-dir plans` creates fresh source-bound
question files under their item IDs. It does not apply answers or require an existing plan file
for each entry.

Use `odfa11y --json batch preview manifest.toml` to check each plan against its
source and show explicit answer deltas from an empty answer set. Use the separate
`remediate preview` command to predict guarded edits. Batch answer previews do not
write evidence directories or call native tools. Plan generation also runs without native tools.

Execution owns workflow settings, native-tool options, budgets and `--resume`.
Preview has no output directory. Plan generation requires a new `--output-dir`.
Use `--quiet` on human execution output to suppress interactive updates.

For execution, use a fresh output directory. Resume with `--resume` and the same manifest,
source and plan bytes, effective settings, tool launcher identities and invocation provenance.
Provenance includes the captured locale settings, platform, versions and schema digests.
CLI tool paths are relative to the working directory. Bare CLI tool names use PATH.
Relative tool paths in named workflow files are relative to the workflow file.
Use a fresh output directory when the manifest, source, plan, effective options
or required run contract changes. The manifest
remains an explicit input. The hidden journal holds the immutable batch identity, staged
bundles, promotion receipts and per-item terminal results. `batch.json` is a derived summary
written when execution starts or stops. After a forced kill, its previous snapshot can lag
the journal. Resume independently verifies a matching sealed bundle before or after its
move to the final item directory. When a promotion receipt exists, its manifest digest
must match. Resume promotes matching staged bytes without executing the item again.
If an invocation stops after it has started execution, the derived summary retains
all verified terminal items, including items it has yet to reach. An expiry before
execution leaves the prior summary and journal unchanged. Resume retries a missing, uncommitted
item and retains terminal preparation refusals.

`--wall-time` is a cooperative invocation budget. Preparation checks it during input capture
and before and after tool discovery. Native version probes, conversion and validation receive
the smaller of their call timeout and the remaining duration. Individual filesystem operations,
input parsing, launcher hashing, process startup and cleanup, and journal reconciliation
can finish after the deadline.
`--evidence-bytes` limits staged
artifact and manifest writes, counting verified evidence retained from prior invocations toward
the same budget. An expired invocation can be resumed with a fresh budget. The manifest is limited
to 1 MiB and 256 items. The staged journal identity must also fit its 1 MiB read limit before
the batch root can commit. Captured input is limited to 256 MiB per source, 8 MiB per plan and 1 GiB
in aggregate. Use a controlled local filesystem for journal and evidence ownership.
