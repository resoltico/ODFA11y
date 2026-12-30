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
odfa11y batch batch.toml --output-dir batch-evidence --profile pdf
```

The nonempty list requires `id`, `source` and `plan` in each item. IDs are unique
ignoring case, 1–64 ASCII letters/digits/underscores/hyphens and start with a letter/digit.
Windows device names and unsafe/absolute paths refuse on every platform. See the generated
[batch command](CLI.md#batch).

The output root must not exist, even empty or linked. Linked ancestors and inputs inside
the proposed output refuse before creation. Repeated read-only sources and hard-linked
plans are allowed. Items execute serially with independent captures and destinations.

`batch.json` records the selected profile, lifecycle, pending and remaining IDs, typed item outcomes,
failures and relative evidence references. A preparation failure appears there alone:
there is no item bundle or fabricated run. Successfully prepared items are ordinary
[runs](EVIDENCE.md), including evidence for later gate failures. A settled run is
`recorded` regardless of its gate outcome. A terminal preparation failure is `refused`.
The strongest
[exit outcome](CLI.md#exit-statuses) wins; failure of one item does not stop the others.

CLI SIGINT/SIGTERM retains completed evidence and reports remaining work.
`pending_ids` describes never-started work. `remaining_ids` also includes started
but unfinished items, such as an interrupted item eligible for resume. Before a batch starts, preparation interruption and budget errors propagate to the
caller. After that checkpoint, interruption or budget exhaustion returns a partial
result with the stop reason and the work that remains. If the summary cannot be
published, the active result includes the summary failure. The durable journal is
authoritative after forced termination.

Progress events carry each item ID and fixed inner steps. Progress is interactive text
stderr only. The `--json` result envelope carries `BatchRecord.as_dict()` as its payload. Verify
existing item bundles with `odfa11y evidence verify batch-evidence/report`, then perform their human reviews.

Required native tools and identities resolve once for the selected batch options.
Later items reuse that result, including a tool failure; each item still prepares independently.

Freshly completed Python batch items expose their stage details. Recovered items expose
their durable exit status, failed stage and evidence reference. `batch.json` remains a summary; full run records stay in each item’s evidence bundle.

## Current batch manifest and recovery

Set `schema_version = 2` and `contract = "serial-journal-1"` before the document tables.
Each entry may specify `options = { warning_policy = "strict", timeout = 30 }`.
Those are the only per-item overrides.

`odfa11y batch manifest.toml --output-dir plans --generate-plans` creates fresh source-bound
question files under their item IDs. It does not apply answers or require an existing plan file
for each entry.

Use `odfa11y --json batch manifest.toml --dry-run` to check each plan against its
source and show explicit answer deltas from an empty answer set. Use the separate
`remediate --dry-run` command to predict guarded edits. Batch answer previews do not
write evidence directories or call native tools. Plan generation also runs without native tools.

Use either `--dry-run` or `--generate-plans` for these operations. Workflow settings,
native-tool options, budgets, `--quiet` and `--resume` apply to execution only. Preview
accepts no output directory. Plan generation requires a new `--output-dir`.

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
execution leaves the prior summary and journal unchanged. A missing
uncommitted item is retried and a terminal preparation refusal is retained.

`--wall-time` is a cooperative invocation budget. Preparation checks it during input capture
and before and after tool discovery. Native version probes, conversion and validation receive
the smaller of their call timeout and the remaining duration. Individual filesystem operations,
input parsing, launcher hashing, process startup and cleanup, and journal reconciliation
can finish after the deadline.
`--evidence-bytes` limits staged
artifact and manifest writes, counting verified evidence retained from prior invocations toward
the same budget. An expired invocation can be resumed with a fresh budget. The manifest is limited
to 1 MiB and 256 items. Captured input is limited to 256 MiB per source, 8 MiB per plan and 1 GiB
in aggregate. Use a controlled local filesystem for journal and evidence ownership.
