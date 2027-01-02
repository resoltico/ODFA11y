# Accessibility scope and limits

Use this guide to interpret a result and decide the remaining native/human work. Source
validity, meaning, exporter behavior, PDF machine checks, fidelity and human acceptance
are separate conclusions. A clean automated report is not an accessibility certificate.

## Document families

| Family | Source decisions and checks | Native PDF boundary |
| --- | --- | --- |
| Text | Headings, lists, references/notes, language, tables, graphics, links, visibility and spacing. | Writer; actual PDF and human gates still apply. |
| Spreadsheet | Sheet names, alternatives/roles, supplied link descriptions; data/header/merge/hidden checks. | Calc; header/validator limitations can block production. |
| Presentation / Drawing | Shared page metadata, graphic decisions and complete navigation order. | Impress/Draw; hidden layers, notes and actual navigation require review. |
| Formula | Supplied spoken alternative and language on packaged native MathML. | Inspect exported math tagging; source alternatives do not establish it. |
| Chart | Metadata, series/labels and local cached-data/range consistency. | Source assurance only. |
| Image | Frame/payload integrity and supplied alternatives/roles. | Source assurance only; ODF deprecates image media types. |
| Database | Offline connection/privacy and supplied declared-object descriptions. | Source assurance only; no SQL, connection or macro execution. |

Kinds follow declared media types, independently of filename extension. Valid family
representations remain required; an office-body Formula wrapper is not supported.
Source-only profiles skip stages above their level; unsupported family exports are not-applicable. Production refuses missing
required PDF assurance. Opaque embedded internals are not certified by source success.

## Writer text structure

List audits check membership, nesting, identities and continuation; typed bullets/numbers
remain review candidates. Counter levels reset at cells/text boxes. Empty/header-only lists
are permitted. There is no typography-based rewrite.

References resolve bookmarks, reference marks, note IDs and internal destinations by their
actual kinds. `office:name` identifies a target, never alternative text. Named ranges may
overlap but must have consistent endpoints in their reading context. Missing/ambiguous
relationships require native editing; no retargeting is inferred.

Effective language resolves paragraph and nested inline styles through named, automatic
and direct formatting, separately for western/Asian/complex channels. Target decisions
create isolated verifiable styles and retain wording/unrelated overrides. Audit uses the bundled
registry for membership. No network lookup, alias rewriting or language guessing occurs. Native reload can normalize language tags. Inspect actual PDF language separately; source
preservation does not establish exact language-tag retention by the exporter.

Target-language ordinals require a separate reviewed plan from linkification, spacer
removal or table-header edits. Identical objects can otherwise occupy shifted ordinals.
Inherited full language tags that prevent a requested component override explicitly refuse.

## Writer table headers

Declared values/formulas and semantic bands establish source-supported data classification;
short labels or visually numeric text do not. Layout candidates/ambiguous intent require
native review and refuse inferred header edits. Actual grid/coverage/band relationships
replace blanket merge warnings. Valid complex/grouped headers are retained. Complex-grid
inspection is bounded to 100,000 cells; simple repeats remain arithmetic. The leading-band
API cannot rewrite unsupported group-level choices.

Row/column header markup is separate from PDF roles. Source header edits do not establish
exported `TH` roles: built-in `PDF016` can block production independently of veraPDF.
Validator compliance alone does not establish correct human header associations.

## Spreadsheet PDF exports

Inspect Calc output for header roles (`PDF016`) and validator table relationships;
production retains actual failures. A sheet rename can also change its
printed header and fail text fidelity (`FIDELITY003`); review/edit that header in Calc first.
Source changes never rewrite cell values/formulas, headers, merges or hidden state.

## Link descriptions

Readable labels, graphic alternatives or `office:title` can establish source purpose.
Supplied descriptions preserve visible text and target names. Source `office:title` does
not establish PDF annotation Contents/Alt: inspect `PDF020` and veraPDF
7.18.1-2/7.18.5-2. Built-in internal-target checks (`PDF018`) remain independent of validator
acceptance. Never rely on one layer alone.

## Graphic roles

Roles resolve legal defaults/common/automatic inheritance and ordered class overlays.
Explicit ODF 1.4 `draw:decorative` changes derive isolated styles; ambiguous contexts refuse.
A role never hides invalid payloads, external resources, scripts or navigation failures.
Groups retain child checks; authored alternatives on decorative objects still need review.
Inspect whether the exporter actually retains the nonsemantic role; undescribed Figure
output retains `PDF008`/veraPDF failures. An all-decorative image cannot establish meaningful content.

The [probe catalogue](CAPABILITIES.md) describes the experiments run by doctor. Actual
results include tool identities and apply only to their authored inputs/environment.
They never imply support for every document or runtime combination.

## ODF schema validation

Unmodified OASIS 1.3/1.4 and W3C MathML 3 grammars ship with notices/provenance. Offline
`audit --schema` validates recognized parts against the declared version, not arbitrary
members. Unsupported versions report `SCHEMA002`; producer violations are `SCHEMA001` warnings.
Within one live document, remediation compares diagnostic messages and stable reported
node/context identities as a multiset. Unrelated metadata does not create a new defect;
an equal diagnostic on another node remains new. Independent document snapshots retain
structural fingerprints; unlocated diagnostics compare by count. libxml2 can expose only one error inside an already
failing model: a passing differential gate means no introduced violation was detected,
not complete conformance. `document.odf_version` relabels; it does not convert markup.

## Preservation boundaries

One allowance-based proof masks only explicitly permitted edit effects. Its characterization
matrix covers every applicable corpus/kind pair; protected content and schema/opaque guards
remain independent. Only permitted effects normalize for protection checks. Wording/order, logical grids,
references, fields, anchors, geometry, comments/processing instructions, foreign XML,
payloads and unrelated styles remain protected. Other families also protect their data,
formulas, navigation, MathML, chart ranges and database bindings. Unchanged members retain
bytes. These checks complement [render fidelity](FIDELITY.md).

Declared signatures are unverified (`PKG011`); all guarded remediation refuses, including
no-op/dry runs. Native export makes no signature claim. Encryption (`PKG012`), duplicate
ZIP names (`PKG009`), unsafe paths (`PKG010`) or malformed manifests block complete access.
Planning/remediation/native work do not select a protected body through those failures.

Tracked changes permit title/description metadata only; language/version/structural edits
refuse. Revision identities and point/range anchors are checked, with unestablished anchors
retaining review. Conditions are not evaluated; cached visibility never authorizes editing
excluded branches. Current notes/text boxes can have qualified targets; annotations,
revision history and hidden/conditional branches stay excluded. Main outline/spacing/spacer
edits have narrower main-flow scope. Spacer removal also excludes lists/tables/fields,
identities/RDF, breaks/page semantics, unknown attributes and non-inert inline content.

Inspection neither accepts revisions nor predicts that tracked deleted text will be absent
from native output. Review the native revision/visibility state. Columns, floating frames, sections and notes retain reading-order review;
declared layout alone does not prove native use/order.

## Native document context and declared dependencies

Guarded export, comparison and runs classify known declarations without fetching resources.
`NATIVE001` identifies external, unresolved, incorrectly addressed or unestablished loading/
execution context. Inline/exact package files or subdocuments can pass, but presence does
not prove decoding/loading. Private captures cannot preserve filename/path fields (`NATIVE002`)
or relative hyperlink destinations (`NATIVE003`), so native operations refuse them without
rewriting authored content. Make hyperlink destinations absolute; XML base alone does not
establish LibreOffice preservation. Source-only audit and remediation remain available.
See [source capture](EVIDENCE.md#source-capture).

The [native policy](../src/odfa11y/odf/export_context.py) covers content/styles/meta,
reachable embedded ODF, reloads, fill/bullet images, chart symbols, SVG definitions/fonts,
form images and rendering XML bases. Files require exact non-directory members; object
folders require content.xml, while OLE needs a file/inline data. Chart self-data `.` is
contextual; parent-data `..` is unestablished. Flat documents cannot resolve package resources.

Navigation/template provenance differs from loaded image data. Presentation show events
are navigation; execution/applets/scripts and nonempty form/table/text database, service
or DDE bindings remain unestablished despite cached values. Empty named bindings identify
no concrete dependency. Opaque internals/dynamic importer behavior remain outside inspection.
Raw `native.libreoffice.export_pdfua` callers own guard policy/isolation.

## Formula declarations

Preflight inspects formulas, conditions, named ranges/expressions and base/source addresses,
including reachable embedded ODF. It does not evaluate expressions or trust caches. Standard
OpenFormula prefixes/unprefixed forms classify equivalently. The subset includes literals,
ordinary operators/calls, bracketed local references and scoped case-insensitive names.
Missing/ambiguous/cyclic names, unknown functions/namespaces, unsupported condition grammars
and dynamic `INDIRECT` refuse. External references/DDE remain limitations even in unreachable
branches. HYPERLINK is navigation but arguments are inspected; string contents are inert.

`CELL("FILENAME")`/`INFO("directory")` refuse captured export; other supported literal
queries classify normally. [Bundled function/query provenance](../src/odfa11y/odf/formula_data/functions.toml)
is offline. Expressions permit 32,768 characters, 4,096 tokens and depth 64; iterative
named work permits 4,096 expansions/depth 64, 100,000 declarations/tree and 64 embedded
directories within package budgets. Exhaustion is explicit incomplete-context refusal.

## Native execution limits

Export, validation and identification share the selected per-call duration, validated by
[`Timeout`](../src/odfa11y/tool_timeout.py). The [generated CLI reference](CLI.md) describes
`--timeout`; CLI and library durations support finite positive fractional seconds and
exclude booleans. Defaults and portable bounds have one owner in `Timeout`.
Timeouts are not workflow deadlines; cleanup adds grace and cannot recover escaped descendants.
See [batch interruption](BATCH.md).

## Threat model

Packages permit 10,000 members/256 MiB declared uncompressed content; flat XML and PDF each
permit 256 MiB. ZIPs are read without extraction; XML disables entities/network access.
PDF permits 5,000 pages/500,000 structure elements. Audit reconciles roles, Link OBJR/page
relationships and page/Form MCID ownership, retaining resource scopes and incoming edges.
Inspected painted graphics are not proof of pixel visibility or correct artifact order.

Unsupported filtered inline-image/color-space boundaries, whole-Form StructParent ownership,
malformed decoding, cycles and exhausted budgets cause explicit incomplete inspection or
`PDF001`/comparison failure. Decoded content and repeated work each have 64 MiB budgets;
arrays permit 10,000 streams, with 5,000 Form invocations/depth 50. Decoder/final-byte checks
do not bound peak memory or raster allocations.

Native tools use argument lists, private profiles, bounded output and process-tree cleanup
where supported (Windows uses taskkill). These controls do not sandbox LibreOffice,
Java/veraPDF, pdfium or importers and do not impose portable CPU/memory/network limits.
Use OS isolation/resource limits for hostile inputs. [Diagnostic redaction](EVIDENCE.md#privacy)
does not make document/PDF/image payloads safe for public sharing.

## Human acceptance

Follow the family's generated `REVIEW.html` before distribution. For text, check **headings**,
**alt-text**, **lists**, **language**, **table-headers**, **link-purpose**, **reading-order**,
**hidden-content**, **colour** and **layout** against actual meaning, navigation and appearance.
Other families add data, forms, page/layer/note, mathematical or database-specific questions.
Nonempty descriptions/tags and validator compliance alone do not establish usability.


## Standards coverage

The [versioned coverage map](coverage.json) separates observations, human judgments,
advisory findings and unassessed scope. The Matterhorn entries apply to PDF/UA-1.
WCAG2ICT guides interpretation for non-Web documents. The edition-specific EN 301 549
entries are technical references.
[ETSI V3.2.1](https://www.etsi.org/deliver/etsi_en/301500_301599/301549/03.02.01_60/en_301549v030201p.pdf)
[ETSI V4.1.1](https://www.etsi.org/deliver/etsi_en/301500_301599/301549/04.01.01_60/en_301549v040101p.pdf)

Writer audits flag a small set of generic terms such as “Image” and “click here”.
The review sheet quotes the authored wording and nearby prose from the same
paragraph, when available. A reviewer can accept a generic link label when the
sentence supplies its purpose. These informational prompts preserve the existing
findings for missing alternatives and link purpose.

The pinned IANA language membership index records its registry date and source digest.
Effective language facts keep RFC 5646 syntax separate from registered, deprecated,
unknown, extension and private-use status. Human review still establishes whether a
language describes the prose. Refresh the index with the release's IANA download and
`python -m tools.update_language_registry DOWNLOAD src/odfa11y/iana-languages.json`.
[IANA registry](https://www.iana.org/assignments/language-subtag-registry/language-subtag-registry)

Contrast is estimated only for the measured solid sRGB subset. In Writer, the subset uses
plain Western text with explicit effective foreground, text background, point size and
weight. In PDF, it uses an explicit solid RGB page and one simple text run with known
typography and no overriding colour/compositing resources. Other backgrounds and render
contexts produce unmeasured reasons. Ratios are compared before rounding.
[WCAG minimum contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)

See [runtime and reader qualification](QUALIFICATION.md) for observed profile limits and
the manual review procedure. The [manual page](odfa11y.1) and
[Bash completions](odfa11y.bash) are generated from CLI declarations.
