# SARIF reports

Confine every input beneath an existing source root:

```sh
odfa11y audit documents/example.odt --sarif audit.sarif --source-root .
```

`audit` and `compare` can write a named SARIF 2.1.0 file. Named files are exclusive by
default. Use `--replace` for an explicitly replaceable regular file. Use `--sarif -` for
raw UTF-8 stdout, with no terminal prose or progress. A literal `./-` names a file.
Raw output and root `--json` are mutually exclusive. With named SARIF and root
`--json`, the result records the report and its output receipt. Reports retain registered rule
IDs, severity and categories. Informational findings use `note`. Decision-kind references are not emitted. Artifact
URIs are escaped relative paths, preserving distinct subdirectories/basenames. Links
resolve before containment checks; an alias leaving the root is rejected. Comparison
artifacts retain both identities. Physical `Report.sources` remains internal.

[Logical ODF locations](RULES.md#locations) identify objects without invented XML line
numbers. Package members are diagnostics, not separate artifacts. Global findings do not
claim an element location.

Messages use registered rule titles. Free-form messages, details, labels and facts are
excluded because they can contain source content, credentials or absolute diagnostic paths.
Logical labels containing host paths/URI credentials refuse. Source identities are never
guessed from labels. The use case preflights identities before inspection or export. An unsuccessful invocation
produces no findings and records the mapped process exit when a valid SARIF destination
was selected. Invalid syntax or destination produces no report. Use a local audit
without SARIF for fuller diagnosis. `--strict` changes the effective gate. Completed
SARIF finding logs use the same bytes across policy selections.

Tests validate against the unmodified official OASIS draft-07 schema and check negative
rule/artifact-index controls. That schema/notice is a source-test input, not a runtime
wheel dependency. Producing SARIF does not upload it anywhere.
