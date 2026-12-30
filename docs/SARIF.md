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
IDs, severity and categories. With human text, view options such as `--width`
and finding filters affect the terminal summary only. Informational findings use `note`. Decision-kind references are not emitted. Artifact
URIs are escaped relative paths, preserving distinct subdirectories/basenames. Links
resolve before containment checks; an alias leaving the root is rejected. Comparison
artifacts retain both identities. Physical `Report.sources` remains internal.

If an audit is interrupted, its human or JSON result retains the reports it
already completed and identifies inputs that remain unmeasured. An interrupted
validator leaves any completed built-in PDF inspection visible. The audit
leaves a requested named SARIF report unpublished and emits no partial SARIF
on raw stdout.


[Logical ODF locations](RULES.md#locations) identify objects without invented XML line
numbers. Package members are diagnostics, not separate artifacts. Global findings do not
claim an element location.

Messages use registered rule titles. Free-form messages, details, labels and facts are
excluded because they can contain source content, credentials or absolute diagnostic paths.
Logical labels containing host paths/URI credentials refuse. Source identities are never
guessed from labels. The use case preflights identities and the named destination before inspection or
export. An unsuccessful inspection or representation can produce diagnostic-only
SARIF with zero findings. Invalid syntax or a refused named destination produces
no report. Native and private details remain outside SARIF. Local text and JSON
can retain a safe explanation alongside a named publication receipt.

The CLI records the exit code for inspection and representation at the time it
encodes SARIF. Later failures writing a named file or stdout affect the command
exit separately. `--strict` can change the encoded inspection exit. Terminal
width, filtering and detail settings leave the SARIF bytes and exit unchanged.

Tests validate against the unmodified official OASIS draft-07 schema and check negative
rule/artifact-index controls. That schema/notice is a source-test input, not a runtime
wheel dependency. Producing SARIF does not upload it anywhere.
