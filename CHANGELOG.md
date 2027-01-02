# Changelog

## [Unreleased]

## [0.10.0] - 2027-01-02

### Action required

- Use Pillow 13.1.0 or newer for the imaging security fix (CVE-2026-137940).
- Use lxml 6.2.1 or newer for XML memory-safety fixes (GHSA-59qx-3jjv-x996, GHSA-27mw-m39x-fm32, GHSA-23p9-v872-36p9, GHSA-p8vp-2pg3-qf7w).
- Use pypdf 7.4.2 or newer for PDF memory-use fixes, including GHSA-q6rc-4jr6-xr5p, GHSA-qhwx-25gm-r8w7 and GHSA-cqgj-xrgp-fjxw.
- Regenerate version 1 plans with `plan create` and review answers again. Use `plan check` to compile the new plan before previewing it.
- Use pypdfium2 5.16.1 or newer. The distribution and its tested lock use the refreshed runtime dependency versions.
- Use `audit --pdf-target ua1` for independent PDF/UA-1 validation. Select the intended target explicitly in Python with `pdf_target`.
- Regenerate older evidence from the source for the version 2 typed ledger. Use its `REVIEW.html` to record a fresh detached review.
- Add the version 2 batch manifest header before creating new batch journals. Resume requires the original manifest, input bytes and effective settings.
- Remove per-item timeouts from source-profile manifests. Start a fresh batch if an earlier run ignored an explicit item timeout.
- Start batches in a fresh output directory when their journal predates the typed sealed ledger. Resume requires the original locale and run context.
- Accept the `env` keyword in injected `NativeTools` version probes to receive the same locale as execution.
- Import `odfa11y.api` for typed Python operations. Select CLI JSON with a leading `--json` and read the single effective outcome in the version 3 envelope.
- Use `evidence verify` for recorded evidence and a fresh detached review under the current review contract. Check disposition separately from exit status.
- Read per-output publication states in CLI version 3, including in an internal failure response. A comparison can complete without difference images.
- Validate `--json --version` with discovery schema v1 and require the selected capability. Current builds advertise `odfa11y-cli/4` and use v3 command envelopes.
- Read JSON audit with `audit-result/4`. Read `unmeasured_inputs` and `interruption` alongside retained reports, and pin the matching workflow and image.
- Read version 6 verification results for recorded readiness, current disposition, exact review IDs and permitted recovery.
- Request `--sarif FILE` or `--sarif -` with `--source-root ROOT`. Accept the recorded inspection exit on successful SARIF 2.1.0 invocations too.
- Select a destination with `plan create --output` and `plan format --output`. Use `--output -` for raw TOML on human stdout.
- Read live batch-result/4 for unmeasured IDs and cleanup failures. Use Python’s `BatchRecord.summary` property for the journal-bound summary.
- Start in a fresh output directory if a prior batch summary lacks journal binding. Preserve the old directory to verify its sealed item evidence.
- Use `batch run`, `batch preview` or `batch generate-plans`. Give native tools and execution limits only to `batch run`.
- Use `remediate preview` for guarded in-memory edits and `remediate publish --output FILE` to write the candidate.
- Have injected exporters write the supplied private destination and return `NativeConversion`. The workflow admits the resulting PDF before use.
- Select strict warning enforcement with `--warning-policy strict`. Workflow depth now selects stages independently of the warning policy.
- Produce separate evidence bundles from smaller source documents when `run.json` would exceed the 32 MiB verification limit.

### Changes

- Stop standalone commands at cooperative checkpoints. Keep completed audits and committed evidence visible, and allow matching batches to resume unfinished work.
- Retain validated SARIF or JSON through the reusable audit workflow. Pin a matching image digest and workflow commit to use the current CLI contract.
- Seal a typed run ledger with declared artifact roles and guard observations for applied, unchanged, unanswered and declined decisions. Derive command and review results from that ledger.
- Read sealed evidence and optional private validator output failures separately. The CLI reports a committed bundle even when the private write fails.
- Request standalone veraPDF checks for PDF/UA-2 or WTPDF accessibility and reuse with `audit --pdf-target`.
- Copy the bundled source with `example copy` for the installed-wheel walkthrough.
- Prepare an indented detached review, finalize an explicit approval or early rejection, and bind an external validator report without replacing production checks.
- Review each required warning exception alongside its exact finding. Blocked offline checklists show these observations for reference.
- Resume interrupted batches without repeating matching sealed items. Resume can finalize journal or summary work after all items settle.
- Preserve verified batch observations and summary-repair guidance when a matched resume is interrupted or blocked. A budget refusal preserves prior checkpoints.
- Preserve competing directories at plan or item publication.
- Review generic Writer graphic alternatives and link labels with nearby prose. Read and print all grouped wording and contrast observations in the offline review sheet.
- Measure registered language membership and bounded text contrast. Supply a versioned standards coverage map and profile-specific publication review.
- Use the qualified macOS Writer stack for PDF/UA-2 production export. The native exporter omits PDF outline bookmarks in this mode.
- Inspect workflow setting origins, profile-specific PDF target qualification, rule explanations and filtered terminal findings. Use `--details` for additional observations.
- Read each offline stage's completion, gate and recorded detail under its own heading.
- Keep machine audit output independent of terminal rendering. Human previews lead with proposed changes, and narrow output wraps long paths, help and command-specific usage.

### Fixed

- Continue document work when stderr is closed or terminal discovery for optional progress fails.
- Preserve the host's SIGTERM handler throughout an embedded CLI call.
- Preserve the committed evidence location if a later durability check or optional output fails, and refuse a competing destination without overwriting it.
- Stop and reap a native tool when the command is interrupted during output-reader startup.
- Resolve explicitly relative native executable paths before probing or running the tool.
- Require successful, complete native version probes with an unambiguous tool-specific version field.
- Treat first and skipped source heading levels as review findings. Accept positive outline levels beyond the supported edit range.
- Require complete stdout, matching report identity and verdict, and consistent failed-rule identifiers and totals in veraPDF reports.
- Use profile-neutral wording for failed veraPDF rules in SARIF and the rule reference.
- Require readable staged PDF structure and at least one page before publishing LibreOffice output.
- Check the retained validator report against the candidate digest, recorded verdict and structured failed-rule details during evidence verification.
- Keep completed batch item outcomes visible when a resumed invocation exhausts its budget.
- Publish the initial batch root with its complete journal, so an interrupted startup leaves either a resumable root or no batch root.
- Read raw SARIF inspection output on stdout and independent difference-image publication failures on stderr.
- Apply the invocation deadline during input capture and native version discovery.
- Report resolved PDF 2.0 namespace roles, contrast observations and reviewed semantic changes before distribution decisions.
- Refuse invalid named settings even when valid flags would have overridden them.
- Report retained ODF schema warnings on the candidate. Strict policy rejects them, and review policy records them as advisories.
- Keep schema diagnostics attached to each document during concurrent audits and runs.
- Order rendered plan answers independently of input table order.

### Contributors

- Restore the refreshed lockfile for zizmor 1.34.0.
- PyPI and GHCR preparation verifies the public checksum receipt and publishes the release distributions locally only after both pass verification.
- Requalify older draft bundles with `tools.check release --draft-bundle DIRECTORY`. Preserve the returned identity to verify the exact version, notes and distributions.
- Use `tools.check boundaries` for exact production imports, facade access and external dependency coverage. The optional local pre-commit hook runs the same stage.
- Declare each owner's dependencies explicitly, including an empty list when appropriate. Keep production type annotations inline.
- Keep nested CLI modules in the CLI owner and qualify distributions from a staged or clean release snapshot.
- Use the Python 3.15.3 development pin and uv 0.14.0 with the refreshed lockfile. CI uses Go 1.27.5 and updated setup actions.
- CI queues macOS verification after other gates pass, using an independently checked LibreOffice installer and the qualified Linux distribution pair.
- CI retries a refused LibreOffice mirror redirect using the same pinned checksum.
- Initialize pinned veraPDF defaults before parallel native checks to avoid first-run configuration races.
- Download the verified draft bundle and use its run-reported identity to verify release assets without rebuilding them locally.
- Read Hypothesis statistics in the required CI logs and the weekly exploratory workflow's test artifacts.

## [0.9.0] - 2026-11-17

- Owner-authored code is AGPL-3.0-only; standards keep their terms. Contributions require the commercial-licensing grant in [PROJECT-NOTICE.md](PROJECT-NOTICE.md).
- Use `run`, `verify-evidence`, Python `batch()` and profile `pdf`; retired command/API aliases and the `verify` profile are refused.
- Regenerate old plans and record consumers: `schema_version` replaces `format`, audit JSON always has `inputs`, and run records no longer contain `outputs` or capabilities.
- Run records carry typed document detection; captured identity uses `source_name` and `source_sha256`. Update readers of the former flat document identity.
- Use `plan NEW_SOURCE --from OLD_PLAN` after source changes; only matching kind/path/fingerprint answers carry live. `--rebind` is removed.
- Plans contain finding-driven questions with context, live headers and inert unanswered blocks; `--all` adds optional overrides. Blank alternative text is refused.
- Preview resolved and remaining findings with `remediate --dry-run`; successful edits can leave accessibility errors. Decorative intent requires an explicit reviewed role.
- Remediation and export refuse existing files unless `--replace`; sources, symlink destinations and occupied evidence directories remain protected.
- Required tools resolve before output: production and `audit --validate` require veraPDF. `--verapdf PATH` selects a tool without requesting audit validation.
- All use cases capture privately without writing beside sources. Native work refuses filename/path fields and relative hyperlinks; make link destinations absolute.
- Unknown ODF media types retain package and structure diagnostics in public audits; unsupported planning/edits and unrelated inputs remain refused.
- Runs execute from available artifacts after finding/validator failures; unreadable sources and guard-refused candidates never supply export inputs.
- Batch preparation failures appear only in `batch.json`; completed runs retain independent bundles and later items continue. Progress events include item IDs.
- Human-review topics now come from concept/family observations, including database privacy, MathML language and source/native assurance boundaries.
- `REVIEW.md` starts with human work, limits its checklist to observed topics and shows source → candidate facts. The manifest alone owns file hashes.
- Review sheets escape authored names, metadata and diagnostics as literal text after path redaction, preventing active HTML, images and links.
- Doctor alone measures exporter capabilities, reporting meanings, related rules and unmeasured reasons; document runs and batches no longer probe or cache experiments.
- Typed decision kinds own answer contracts, target domains and direct edits. Rule IDs use one condition per concept; update integrations against the [rule catalogue](docs/RULES.md).
- Schema regression checks keep existing defects stable through in-memory metadata edits and still reject equal-message defects introduced on other nodes.
- One style resolver and allowance-based preservation proof replace family-specific mechanisms; protected XML, opaque content and schema-regression guards remain independent.
- Built-in PDF audits report malformed annotation collections/entries as incomplete inspection instead of measuring zero links.
- PDF checks share one bounded reader/Form walk and typed inspection data. URI issues retain other comparison checks; bitmap-size mismatches are geometry changes.
- veraPDF parsing refuses incomplete jobs, inconsistent verdicts/rule counts and malformed bytes, including invalid UTF-8; incomplete validation cannot pass production.
- All nine use cases return frozen contracts with derived exit status. Every command supports JSON; core owns plannability, remedies and SARIF preflight.
- Interactive batch progress identifies each item; scalar contract errors use plain expected types, and timeout guidance follows the shared policy.
- CLI text renders core facts before one verdict, with terminal escaping and one output writer. SIGTERM handling belongs to the CLI; library interruption propagates.
- Run and batch text retain recorded refusal/preparation problems and typed recovery remedies.
- Requires pypdf 7.1.0 or newer for security fixes; restore the refreshed runtime, development and audit lockfile, including pypdfium2 5.15.2.
- CI pins veraPDF 1.30.4 and updated build/analysis tools; restore the declared toolchain before running contributor commands.
- Use `python -m tools.check` for checks and dependency audits. CI verifies all stages with LibreOffice and veraPDF on Linux, macOS and Windows.
- Source archives now contain only build metadata, README/license and runtime source/notices; clean rebuilds and installed-wheel examples qualify distributions.
- The invented corpus has one family/purpose manifest and builder; fixture bytes and preservation expectations remain intact. See the [walkthrough](docs/WALKTHROUGH.md).

## [0.8.0] - 2026-10-28

- Requires Python 3.15+; restore the refreshed lockfile, including major dependency upgrades and patched PDF/image handling.
- Use the root application API with `Tools` and `Profile`; results own exit status. Internal workflow imports have no compatibility aliases.
- Generate source-bound decisions with `plan`/`--plan`; regenerate old configurations. Changed sources require explicit `--rebind`, with target fingerprints and preservation still enforced.
- Use `verify` and profile `source`. Paragraph style diagnostics appear in `audit`; the separate `styles` command is removed.
- Update consumers for typed `facts`/`decisions`, concept rule IDs and [published schemas](docs/SCHEMAS.md). Page annotations now warn and fail strict profiles.
- Invalid arguments/plans exit 4; aggregation uses 3 > 4 > 2 > 1 > 0. Refused remediation exits 2; passing dry runs exit 0 with no published destination.
- Progress observers receive typed events; the validator stage is `validate-pdf`. Remediation retains all outcomes and refuses failed candidates atomically.
- Use `Family.DRAWING`; presentation/drawing share page semantics. Family contracts use typed preservation snapshots; native and PDF responsibilities have distinct owners.
- Audit Writer lists, references/notes, script-channel language, table relationships and revision/visibility scope. Ambiguous intent and reading order retain native/human review.
- Apply per-target language decisions without changing wording or unrelated overrides. Ordinal language choices require a separate plan from structural edits.
- Exporter probes record scoped results and cache conclusive observations per batch. Native limitations never waive document-level PDF checks.
- Content checkpoints detect namespace-sensitive XML edits and refresh derived caches. Inspection and execution bind to the same captured bytes.
- Flat drawing layers count once; graphic style cascades handle absent names. Contributor checks retain complexity and dependency boundaries without file/function size caps.
- Redact Windows tool-failure paths before Markdown escaping so review sheets do not expose local directories.

## [0.7.0] - 2026-10-16

### Breaking

- Graphic decisions and operations are now `GraphicAlternative` and `SetGraphicAlternatives`, serialized as `set_graphic_alternatives`. Update Python imports and consumers of serialized plans; no compatibility aliases remain. Existing family `graphics` tables remain available.
- JSON report format 5 uses current-body, note and text-box targets and stronger reviewed fingerprints. Regenerate templates/fingerprints after upgrading. Ordinal link-description plans must be separate from address linkification and table-header changes; legal unique ID targets can compose when structural guards permit them.
- Guarded remediation refuses declared signatures, including empty/no-op plans and dry runs. Manifest encryption, duplicate package names and unsafe archive paths block complete inspection, planning, remediation and guarded native export; signatures remain unverified. Use a deliberately prepared supported source in the native application. Low-level storage, `save()` and direct operation calls remain caller-owned surfaces.
- Native work refuses unestablished formula loading, dynamic references, unsupported namespaces/functions/condition grammars and captured filename dependencies. Named dependencies use bounded traversal without multiplying parser recursion; exhausted budgets produce explicit incomplete classification. Original exports retain original identity subject to the other guards; source inspection remains available. See [Workflow](docs/ACCESSIBILITY.md#formula-declarations).
- `TXT020` classifies valid merged-cell complexity as a header-relationship review warning; unresolved/malformed grids remain errors and production strict warnings still fail. This change does not establish accessible header relationships.
- Selected high-level timeouts now govern veraPDF as well as LibreOffice; audit/work defaults are 120 seconds. Direct `validate_pdfua` retains 180 seconds. Invalid/nonfinite/boolean values and durations beyond `(2**32 - 2) / 1000` seconds refuse before side effects; fractional library values remain supported.
- Human-readable CLI reports show findings and actual gate outcomes, wrap text and escape terminal controls. Consumers parsing terminal text should use JSON or SARIF and review the report-format change above.

### Added

- Explicit ODF 1.4 decorative decisions resolve supported style inheritance/class overlays and derive isolated styles without changing shared authored peers. Meaningful/decorative choices, alternative conflicts, interactive/text-bearing objects and unestablished style scopes remain explicit review/refusal states. Role changes without an explicit established style reference refuse because introducing a style can alter native placement. Reviewed group, link and page fingerprints include descendant graphic style dependencies. Decorative declarations never suppress payload/resource diagnostics. Measured LibreOffice 26.8.1.1 ignores the native property, retaining strict `PDF007` and veraPDF failures; no PDF artifact behavior is promised.
- `LinkDescription` and family `SetLinkDescriptions` author supplied `office:title` through `text`, `spreadsheet`, `presentation` and `drawing` link tables. Destinations, visible labels, geometry and authored target Names remain protected; no descriptions or Names are inferred. Measured LibreOffice 26.8.1.1 ignores `office:title` for PDF alternate descriptions, retaining strict `PDF019` and veraPDF failures.
- Public core operations support incremental document inspection, guarded export/comparison, partial tool diagnostics, template/style inspection, remediation and evidence publication without the CLI. [API examples](docs/API.md) run against the installed wheel outside the checkout. CLI help provides examples, recovery guidance, typo suggestions and interactive progress while keeping machine output clean.

### Fixed

- Text processing distinguishes current flow from stored revisions, annotations, conditionally hidden paragraphs and conditional/foreign branches. Empty paragraphs carrying identities, RDF metadata or structural attributes are preserved. Only title/description metadata edits are supported for revision-bearing sources. ODF spaces/tabs/breaks retain word boundaries; protected XML checks reject damaged existing references, geometry, fields, history and unrelated styles while permitting reviewed, idempotent edits and bounded logical repeats.
- Language defaults preserve scripts, numeric regions, variants, extensions/private and grandfathered syntax with standard component/full-tag properties across all three default channels. Stale competing declarations are replaced; local authored overrides remain untouched. Ambiguous targets and invalid declarations produce explicit refusals or incomplete-inspection findings, without registry lookups or alias inference. Native reload can still drop/alias tags (`zh-Hant-TW` → `zh-TW`, `i-klingon` → `tlh`, `zh-cmn-Hans-CN` → `cmn-Hans-CN`); exact native preservation remains an exporter condition. Source success is not an accessibility certificate or a waiver of human, PDF and fidelity checks.
- Paragraph style resolution respects legal common/automatic scopes and protects inherited page breaks, master-page assignments and page-number resets. Conditional, duplicate, cyclic and broken style contexts cannot authorize spacing or spacer removal. Paragraph class overlays and conditional style references remain read-only unresolved contexts; spacing edits refuse rather than copy incomplete base properties.
- Strict warning-only pipeline failures, successful gate warnings and bounded tool diagnostics remain visible. Evidence sheets distinguish validators that did not run from failed validation/execution. Evidence verification documents its stable bundle/ancestor namespace prerequisite; integrity does not establish accessibility, authenticity or review quality.

### Internal

- Source archives are checked against Git-derived contributor paths/bytes, including `.gitignore`, docs, tools and native fixtures. Generated contributor caches and root build outputs are excluded while nested authored paths remain checked. Extracted contributor checks rebuild and inspect the archive after property tests; installed-wheel examples/tests run outside the original checkout; wheel/sdist contents and byte reproducibility remain release checks.
- Release state queries fail closed on unsuccessful/malformed responses and inspect exact tags/releases, including drafts. Draft/publication verification binds the requested commit, notes and preserved asset bytes; correcting an unpublished draft requires explicit handling. Public release publication remains separately authorized.
- Native interruption tests retain termination/process-tree deadlines. Windows installer retries keep the pinned checksum and installer exit checks. Required property checks retain 200 examples; successful temporary test outputs are cleaned and useful failure evidence is retained.
- Package boundaries reject real import/interface/cycle violations. CI caches remain keyed by pinned tools and saves are limited to main; manual release checks bypass dependency-cache restoration.
## [0.6.0] - 2026-10-09

### Breaking

- **Relative PDF URI links.** Comparison requires an explicit absolute catalog Base in a supported scheme; an unestablished relative context now refuses rather than claiming preservation. Author absolute URI targets or a supported Base. Only URI actions on Link annotations are compared, not every bookmark, launch action or hidden PDF reference; see [Fidelity](docs/FIDELITY.md).
- **Source audit warnings.** Recognized native-resource limitations now produce `ODF012`, and authored filename/path fields produce `ODF013`, with `native_export_limitations` report metadata. `audit --strict` can therefore exit 1 without exporting. Review the reported declarations and fields before strict audit or native export; source-only `inspect` retains them for review.
- **Pipeline capture.** Source directories must permit private temporary inputs beside the resolved source. Physical source/candidate capture is capped at 256 MiB independently of the ZIP declared-payload budget, so excessive headers/padding can be refused. Nonregular inputs and substitutions of the selected file are rejected before copying without waiting for FIFO data. Use a writable isolated workspace whose ancestor directories remain stable throughout processing; parent exchanges/renames and concurrent in-place writes are outside this guarantee.
- **Native export dependencies and identity.** Captured pipeline export refuses authored filename/path fields (`ODF013`). Guarded native export refuses recognized external, unresolved or unestablished declarations (`ODF012`), including unused fill/bullet, chart-symbol, SVG definition/font and form-image-data references. File targets need exact non-directory members; embedded ODF objects can address subdocument folders, while OLE targets need a file or inline data. Script/application execution, applet, nonempty named/IRI database/service/DDE bindings and auto-reload loading remain unestablished. Review/embed required assets in the native application or use source-only inspection. Direct original export retains filename/path identity but still refuses unsupported resource declarations. Ordinary navigation remains distinct, and moving an ODF output can change relative targets. This declaration preflight does not inspect all opaque embedded internals or sandbox native tools; caller-controlled OS/network/resource isolation remains necessary for untrusted inputs. See [native boundaries](docs/ACCESSIBILITY.md#native-document-context-and-declared-dependencies).
- **Evidence API and privacy.** `write_bundle` callers must designate redacted report artifacts with `diagnostics`; other artifacts retain their bytes regardless of suffix. Treat document/PDF/image payloads as private authored content that can contain paths; see [Evidence](docs/EVIDENCE.md).

### Added

- PDF audit enters invoked Form XObjects with stream-specific MCIDs, scoped resources and bounded nesting/reuse. Page/Form correspondence extends `PDF020`/`PDF021`; whole-object `/StructParent` ownership and unsupported cycles/depth/invocation work produce explicit incomplete-inspection refusal. This establishes inspected content correspondence and nonartifact graphic operations, not pixel visibility, reading order or PDF/UA conformance; see [PDF diagnostic limits](docs/ACCESSIBILITY.md#threat-model).
- Text/JSON multi-input audit retains completed reports and continues to later inputs after an unreadable file, identifying each failure on stderr and returning execution status 3. Failed inputs do not become clean reports. SARIF retains global identity/confinement preflight and no partial log on execution failure.

### Fixed

- Configuration and the public `FidelityPolicy` reject nonfinite raster tolerances, unknown pagination modes and invalid numeric types/ranges with `ConfigError` before export or comparison. Finite tolerances above 1.0 remain supported.
- Fidelity compares effective URI link destinations using direct/indirect catalog Base and action values, detecting Base-only destination changes and accepting equivalent relative/absolute targets. Query/fragment semantics, percent encoding and duplicate counts are retained; malformed URI components refuse, while valid IPv6 and encoded delimiters remain supported. Missing targets retain `FID004`, and added targets retain informational `FID006`.
- Unsupported PDF stream decoding and malformed decoder-parameter types produce structured `PDF000` audit refusal or controlled comparison execution failure without a traceback. Malformed annotation and descendant-font shapes also refuse rather than crashing or silently skipping inspection. CLI audit/compare reject nonregular inputs promptly, preserving ordinary regular-file aliases.
- Enormous positive DPI outside the renderer's numeric range is refused before float conversion. Representable DPI retains the existing 20-million-pixel budget and `FID007` refusal; no arbitrary small DPI maximum is added.
- Audit/compare show the effective `--strict` command gate on stderr without changing error-only `Report.passed` or structured report formats. Missing SARIF root advice names `--source-root` and containment requirements; help explains timeout units/defaults and `verify` versus required veraPDF validation with warning gates in `production`.
- Evidence publication preserves document payload bytes, redacts structured diagnostic values without corrupting XML/JSON and records final staged artifact hashes. Failed runs retain artifacts from completed stages, including a remediated document when a later gate fails. Evidence does not include a separate original ODF copy; retain the original input separately. Authored private content can remain in payloads.
- Audit and fidelity enforce the 64 MiB budget for unique consumed decoded page/Form, XMP, text CMap/encoding and applicable embedded Type1 data, plus a separate 64 MiB content-invocation work bound for tagged and untagged PDFs. Supported filter-output controls and stream/depth/invocation limits refuse incomplete inspection; they do not bound total peak memory or provide OS isolation.
- Shared marked-content references no longer hide multiple owners: `PDF022` counts incoming references through shared containers, while active-path cycle and traversal-work controls bound inspection.
- Pipeline stages process one captured source and record its digest separately from the original display identity. Baseline and validated candidate exports share the resolved source directory, including ordinary file aliases; the opened identity must match selection. Under the stable ancestor-namespace prerequisite, partial owned captures are cleaned on ordinary failure/interruption. Authored location fields remain unchanged in source-only work and are refused where staging cannot retain their identity.
- Unavailable required veraPDF produces failed stage `verapdf` and execution status 3; optional audit validation retains warning/strict-warning behavior.
- Standalone CLI commands and batch handle ordinary SIGINT/SIGTERM through scoped active-tool cleanup where the platform permits it, retaining completed evidence. Windows forced termination, SIGKILL and power loss can bypass cleanup/publication; there is no implicit recovery or automatic resumption. See [batch interruption](docs/BATCH.md).

### Internal

- Native compound Writer/Calc regression cases retain independent positive and stricter exporter-failure controls.
- CI bounds macOS LibreOffice provisioning to ten minutes and records verbose progress while retaining current-release selection and full native gates.
- CI pins stable veraPDF 1.30.3 with its reviewed SHA-256 alongside the exact version.
- PDF consumption uses the shared bounded scanner and reuses completed auxiliary-resource inspection.

## [0.5.0] - 2026-10-07

### Breaking

- **Plans and Python operations.** Graphic descriptions use `[text.graphics]` and
  `[spreadsheet.graphics]`, the shared `GraphicDescription`, and each family's
  `SetGraphicDescriptions`. Table decisions use `MarkTableHeaders` with structured
  `TableHeaders(rows, columns, fingerprint)` entries; integer TOML shorthand is rejected.
  Update imports and configuration to these contracts; no aliases or migration shims exist.
- **Finding locations.** Reports are format 4. Named targets use percent-encoded
  `[name=…]`, heading XML identities use `[id=…]`, and unnamed targets use plain ordinals
  such as `table[2]`. Update consumers to the grammar in [Rules](docs/RULES.md#locations).
- **Document metadata.** Supplied titles and descriptions must be nonblank. Omit fields
  to preserve existing metadata; clear metadata in the native application when intended.
- **Base media types.** Retired `application/vnd.oasis.opendocument.database` and
  `application/vnd.sun.xml.base` aliases are rejected. The standard Base media type is
  `application/vnd.oasis.opendocument.base`.

### Added

- **Presentation and drawing families.** Native Impress and Draw documents have separate
  page/shape audits, reviewed descriptions and complete navigation decisions in
  `[presentation]` and `[drawing]`. Standard ODF 1.4 native fixtures exercise schema,
  PDF/UA validation, fidelity and evidence with independent missing-alternative controls.
- **Explicit text semantics.** Reviewed heading levels and leading table header columns
  are configurable. Targets are preflighted before editing; repeated table declarations
  are split only when that preserves data and identities. Crossing spans and unsafe repeat
  splits fail without publication. Writer exports corrected heading roles. Its current
  header-column export omits PDF `TH`; strict PDF gates continue to reject that omission,
  even when veraPDF reports compliance.

- **Formula, Chart, Image and Base source semantics.** Supplied alternatives and object
  descriptions preserve mathematical expressions, chart data, images, SQL, bindings and
  opaque storage. Normative MathML 3 schemas are bundled under the W3C license. Optional
  native metadata parts can be created explicitly. Math tagging failures remain visible;
  Chart, Image and Base have no PDF export contract, and required production stages fail.
- **Batch workflows.** Strict manifests run independent items with atomic evidence and
  aggregate status. Failures continue; graceful interruption retains completed bundles
  and marks pending work. Forced termination leaves an incomplete running summary.
- **SARIF 2.1.0.** Audit and comparison reports expose registered rules and logical
  locations through explicit, confined source identities. Arbitrary source diagnostics
  and metadata are excluded to protect privacy; see [SARIF](docs/SARIF.md).

### Fixed

- **Installer paths.** The pinned veraPDF installer handles XML-significant characters in
  its destination path.
- **PDF graphical content.** Described illustration-only PDFs no longer fail solely for
  having no extracted text. The content gate reconciles Figure references with executed
  graphical operations on their actual pages; empty, orphan and artifact-only declarations
  remain failures. This is structural content evidence, not proof of pixel visibility.
- **Namespace integrity.** XML fingerprints preserve inherited bindings used by formula
  and other attribute values while ignoring harmless metadata namespace additions.
- **Preservation and reviewed targets.** Table fingerprints cover complete logical data;
  graphic fingerprints include position and payload bytes while remaining stable across
  header-wrapper edits. Spreadsheet postconditions protect formulas, values, references,
  repeats and geometry. Opaque package resources and flat binary data cannot change during
  source remediation. Malformed or non-leading table header bands produce `TXT022`.

### Internal

- **Uniform authored-code gates.** Nested and hidden source files reach lint and type
  checks. Size, complexity and argument limits have no historical exemptions. Central
  lint exceptions must select exact current rules, carry reasons, match authored scopes
  and suppress real diagnostics; unused and overlapping masks, inline suppressions and
  hidden analyzer configuration are rejected. See [Development](docs/DEVELOPING.md).
- **Version authority.** `pyproject.toml` declares the app version. Installed reporting and
  release validation derive from it, with isolated wheel checks.
- **Gate efficiency.** PR checks no longer duplicate branch-push checks; main, version-tag
  and manual runs remain authoritative. Integration uses two isolated workers with crash
  restarts disabled; unit coverage remains sequential. Coverage append and all generated
  property cases are retained. Cached Go tools are isolated from release builds.

## [0.4.0] - 2026-10-07

### Breaking

- **LibreOffice runtime.** PDF export and exporter self-tests require LibreOffice 26.8 or
  newer. Older or unidentifiable installations are rejected. Install a supported runtime;
  no compatibility mode or migration shim is provided.
- **Finding locations.** JSON reports are format 3. A finding's `location` is no longer a
  string naming storage (`content.xml paragraph 3`, `document paragraph 3`) but an object
  `{"path", "member"}` or `null`. `path` is logical and identical for equivalent `.odt` and
  `.fodt` sources (`content/paragraph[3]`, `content/heading[2]`, `content/table[Data]`,
  `meta/title`); `member` carries the package member only for package-level findings such as
  `ODF004` (`manifest`, `META-INF/manifest.xml`). Paragraph indexes no longer count headings,
  heading text moved into the finding's `details.text`, and a finding about a source that
  cannot be opened (`PKG000`, `PDF000`) has no location. `TXT050` is one finding at `styles`
  instead of a list of members, and `ODF900` messages name the part, not the member. The
  Python API takes `Location` in `Report.add`. The grammar is in
  [Rules](docs/RULES.md#locations).

### Added

- **Spreadsheet family.** Spreadsheets (`.ods`, `.ots`, flat `.fods`) now have their own
  semantic audit and plan, as the second implementation of the adapter contract. New rules
  `SHEET001`–`SHEET008` report a sheet without a name or with a default name (`Sheet1`), a
  data-like sheet with no header rows or with merged cells, a picture, chart or object without
  a title or description, hyperlink text that is a raw address, empty sheets after the last
  sheet with content, and hidden sheets, rows or columns. Two operations are configured in a
  new `[spreadsheet]` table: `spreadsheet.sheet_names` renames sheets from an explicit
  mapping, and `spreadsheet.alt_text` sets the title and description of frames, with
  fingerprints as in `[text.alt_text]`. `odfa11y template` lists both, and the review
  checklist has spreadsheet items. See [Rules](docs/RULES.md) and
  [Configuration](docs/PLAN.md#registered-decisions).
- **Conservative sheet renaming.** A rename fails, and nothing is written, for an
  unknown sheet, an invalid or colliding new name, a chained or swapped rename, any sheet that
  a formula, range or link refers to by name, and every sheet of a document that embeds
  charts or scripts, or uses dynamic reference functions (`INDIRECT`, `ADDRESS`, `HYPERLINK`).
  Reference matching includes case variants and URL-escaped names. References are not rewritten; table view
  settings and the active-sheet selection follow the renamed sheet.
- **Spreadsheet PDF export.** The pipeline exports spreadsheets with LibreOffice's
  `calc_pdf_Export` filter and runs the PDF audit, veraPDF and the fidelity comparison on
  them. LibreOffice 26.8 table exports can fail `PDF015` and veraPDF 7.2-43. Earlier
  failed gates skip downstream validation;
  [Accessibility](docs/ACCESSIBILITY.md#spreadsheet-pdf-exports) records the tested limits.
- **Marked-content reconciliation in the built-in PDF audit.** Each page's content stream is
  scanned and compared with the structure tree. New rules: `PDF020` (error, an MCID that no
  structure element refers to), `PDF021` (warning, a reference to an MCID its page does not
  contain), `PDF022` (warning, an MCID referred to more than once) and `PDF023` (error, text
  shown outside tagged content and `/Artifact`). Content of form XObjects is not scanned.
  Filtered inline images and unsupported inline color spaces produce `PDF000`; raw image
  samples are skipped by their dimensions. Decoded page content above 64 MiB per document is refused as `PDF000`, like the other input limits.
  Reports of tagged PDFs may now contain these findings; the audit is still not PDF/UA
  validation.
- `odfa11y doctor` now exports a synthetic one-hyperlink document with the installed
  LibreOffice and reports `pdfua_link_descriptions: supported` or `unsupported` (also in
  `--format json`). The self-test requires an explicitly named link to retain its PDF/UA-1
  description. Writer links require a meaningful Name (`office:name`); see
  [link descriptions](docs/ACCESSIBILITY.md#link-descriptions).
  `PDF019` remains an error. `doctor` accepts `--soffice` and `--timeout`, and now exits `3`
  when LibreOffice is missing or its export fails, after printing the versions it found.
  Text pipeline exports record the same capability under `toolchain.LibreOffice` in
  `run.json`, using one isolated self-test export per run. Probe files are not bundled.

### Changed

- Documents of a spreadsheet kind are no longer served by the generic adapter: `audit`
  reports `adapter: spreadsheet` and no longer emits `ODF009` for them, `SHEET` findings can
  now fail an audit or `--strict` run, and the pipeline's PDF stages run instead of being
  `not-applicable`. Renaming a sheet changes the name Calc's default page
  header prints, which the fidelity stage reports as `FID003`.

### Fixed

- PDF audit enforces the file-size limit before constructing the PDF parser, so an
  oversized input is rejected before parsing starts. The size threshold is unchanged.
- The text-preservation check no longer counts the image bytes that a flat XML document embeds
  (`office:binary-data`) as visible text, so a flat and a packaged copy of one document
  compare equal.

### Internal

- A regression corpus of fourteen small documents authored by LibreOffice Writer 24.2
  (`tests/corpus`, nineteen files including flat-XML twins) is audited for its exact rule
  ids, hashed, checked for package/flat equivalence and schema validity, and remediated
  idempotently; an integration test runs the pipeline on three of them with real LibreOffice.
  The sdist ships the corpus with the tests.

## [0.3.0] - 2026-10-07

This release makes the ODF core independent of any document family: ODFA11y now recognises
every kind of OpenDocument file, packaged or flat, and the text-document logic became the
first *family* plug-in. It is a deliberate break from 0.2.0 with no compatibility layer; the
configuration file, the report and evidence formats, the rule identifiers and the Python API
all changed. Review the **Breaking** list before upgrading.

### Breaking

- **Python API.** `OdtDocument` is `OdfDocument` and `OdtPackage` is `PackageStorage` (a ZIP
  package; `FlatXmlStorage` is its flat-XML sibling), `audit_odt` is `audit_odf`, and
  `ODT_MIMETYPE` is gone. A document is read through logical parts
  (`document.tree(Part.CONTENT)`), never member names. Everything specific to text moved to
  `odfa11y.families.text`: the operations `LinkifyAddresses`, `RemoveEmptySpacers`,
  `NormalizeSpacing`, `SetAltText`, `MarkHeaderRows`, their `AltText` and `HeaderRows`
  parameters, and the text helpers formerly in `odfa11y.odf`. `Operation`, `Outcome` and
  `Status` are in `odfa11y.adapter`; `odfa11y.remediation` keeps `remediate`, `SetMetadata`,
  `SetOdfVersion` and `RemediationResult`. `export_pdfua` takes an `ExportSettings` (including
  the family's PDF filter), `write_bundle` takes a `Redactor`, `PipelineOptions` selects a
  `profile` instead of `verapdf`/`strict`, and `SchemaResult.violations` holds `Violation`
  objects.
- **Configuration.** Family decisions moved under the family's table: `[remediation]`,
  `[table_headers]`, `[alt_text]` and `[spacing]` are now `[text.remediation]`,
  `[text.table_headers]`, `[text.alt_text]` and `[text.spacing]`. A header entry may also be
  `{ rows = N, fingerprint = "…" }`. `[document]` and `[fidelity]` are unchanged. A table for
  another family, or for a family the document does not belong to, is an error.
- **Rule identifiers.** Text rules are renamed `TXT…`: `SEM001`–`SEM005` → `TXT001`–`TXT005`,
  `IMG001` → `TXT010`, `TBL001`/`TBL002` → `TXT020`/`TXT021`, `LNK001` → `TXT030`, `LAY001` →
  `TXT040`, `STYLE001` → `TXT050`. `PKG001` (no declared media type) and `PKG002` (an optional
  package member is missing) are now warnings with new meanings; `ODF004` compares the
  manifest with the document's own media type. Remedies are the new config keys
  (`text.alt_text`, …).
- **Reports.** JSON reports are format 2: `kind` is `odf`, locations name the stored member
  (`content.xml`, or `document` for flat XML), and `metadata` carries `document_kind`,
  `media_type`, `layout`, `family` and `adapter`.
- **Command line.** `pipeline` selects `--profile {inspect,verify,production}` (default
  `verify`) and no longer takes `--verapdf` or `--strict`; `production` is the old
  `--verapdf --strict`. `template` refuses a document it cannot read instead of printing an
  empty plan, and `styles` is available only for families that define it.
- **Evidence.** `run.json` is format 2 (`document` replaces `input`, plus `plan_sha256`,
  `profile`, `fonts`, `libraries`, `environment`, `human_review`; stage `identify-source` and
  status `not-applicable` are new). The remediated file keeps the source's extension
  (`remediated.fodt`, not always `remediated.odt`). `check-evidence` treats the manifest as
  untrusted and reports symbolic links and nested files it used to ignore.
- **Generated styles.** `NormalizeSpacing` names its styles `A11ySpacing_<style>_<digest>`.
  A style named that way is reused only when it is provably ODFA11y's own derivation; one made
  by version 0.2 has no digest, so re-applying a plan to a 0.2 output is not recognised (apply
  the plan to the original instead).

### Added

- **ODF family core.** Every OpenDocument kind is recognised from its declared media type,
  packaged or as flat XML (`.fodt`, …): text, spreadsheet, presentation, graphics, formula,
  chart, image and database, with templates, master and web documents and the deprecated and
  legacy media types. New findings report an unrecognised media type (`ODF005`), a body that
  contradicts it (`ODF006`), a misleading extension (`ODF007`), deprecated or legacy kinds
  (`ODF008`), a family without semantic audit (`ODF009`) and a flat root that is not
  `office:document` (`ODF010`) or a package's content root that is not
  `office:document-content` (`ODF011`). Packages need only a manifest and content: a missing
  `mimetype`, `styles.xml` or `meta.xml` is a warning, not a rejection.
- **Document families.** The text family is the first implementation of the adapter contract;
  other families are served by the generic adapter (common checks, common `[document]`
  decisions, an honest `ODF009`) until they get their own. A plan for another family's
  operations is refused, as is remediation of an unrecognised document.
- **Assurance profiles** for `pipeline`, recorded with their effective gates, and stages that
  are `not-applicable` rather than skipped when a family has no PDF export; `production`
  fails such a document because it requires PDF validation.
- **Plan fingerprints.** `template` prints a fingerprint for each graphic and table it
  suggests; an entry carrying one fails when the object it addresses has drifted.
- **PDF link correspondence.** Each link annotation must be referenced by a Link element on its
  page (`PDF016`); `PDF017` reports a Link element that refers to no annotation and `PDF018` an
  annotation referenced from another page; `PDF019` reports a link with neither `/Contents`
  nor a Link element `/Alt` (newer LibreOffice releases omit the description that older ones
  derive from the link text).
- **Resource limits.** Tool output is captured only up to a size limit and a timed-out tool's
  process tree is killed; PDFs above 256 MiB, 5,000 pages or 500,000 structure elements are
  refused; flat XML is limited to 256 MiB.
- Evidence records the document's kind, layout and adapter, the fonts of both PDFs and the
  libraries and locale of the run.

### Fixed

- `check-evidence` followed absolute manifest names, `..` components and symbolic links out
  of the bundle, and ignored every file named `manifest.json` wherever it lay.
- Evidence leaked local paths: a failed LibreOffice run recorded its whole command line, and
  even a successful run wrote the temporary working directory into the raw veraPDF report. All
  textual evidence now passes through a redactor and failures record bounded, path-free
  diagnostics.
- The schema regression gate compared violation messages only, so a violation fixed in one
  place hid an identical one introduced elsewhere. Violations are now identified by their
  failing element.
- The built-in PDF check passed a document when any one Link element existed, however many
  link annotations lacked one.
- `NormalizeSpacing` could reuse or reinterpret an author's style that happened to have its
  generated name, and removed same-named styles; it now fails without touching them.
- Two alt-text selectors addressing one graphic silently overwrote each other; selectors are
  now resolved before any edit and conflicting assignments fail.
- `template` reported success for an unreadable or nonexistent document; it now refuses.
- `pipeline` could fail before publishing evidence when the source could not be read; it now
  publishes a bundle naming the failed stage.
- Setting the language created `office:styles` after the body in documents without one,
  which the schema gate rejected; setting metadata on a flat document without `office:meta`
  did the same. A package without `meta.xml` is refused with a clear message.
- Text rules matched headers and footers of flat documents (which a package keeps in
  `styles.xml`), so the same document audited and edited differently by layout. Text queries
  are now scoped to the document body.
- Flat documents lost their comments, processing instructions and a DOCTYPE when edited.
- `remediate` rewrote documents the audit refuses: an unrecognised media type, or a manifest
  or body that contradicts the mimetype. It now refuses them. Blank titles and descriptions
  are refused instead of written empty; `en_US`-style language tags are normalised to BCP 47
  and private-use tags are accepted.
- `check-evidence` crashed on a manifest name that is not valid text and echoed 5,000-character
  names; names that other filesystems cannot hold (Windows device names, trailing dots, `:`),
  names that differ from `manifest.json` only in case, and artifacts named `run.json` or
  `REVIEW.md` are now rejected.
- A damaged `mimetype` member (stray whitespace, non-ASCII bytes) ended the audit as an
  unrecognised type; it is now a `PKG001` warning and detection continues from the manifest.
- On Windows, `soffice --version` never returns; LibreOffice is identified by its file
  version there.

### Internal

- Package boundaries (`odf` core, `adapter` contract, `families.<family>`, registry) enforced
  by tach with families as nested modules, plus a quality gate that fails when core code names
  a family's XML elements. A test registers a stand-in family through the registry alone.
- Synthetic documents of every kind, as packages and flat XML, are tested for detection,
  audit, schema validity and cross-family rejection.

## [0.2.0] - 2026-10-07

This release is a deliberate break from 0.1.0 with no compatibility layer: the Python
API, command line, configuration file and report format all changed. Review the
**Breaking** list before upgrading.

### Breaking

- **Python API.** The flat modules became packages (`odfa11y.audit`, `odfa11y.remediation`,
  `odfa11y.pdf`, `odfa11y.report`, `odfa11y.odf`, `odfa11y.fidelity`, `odfa11y.evidence`,
  `odfa11y.config`, `odfa11y.pipeline`, `odfa11y.cli`); each package's API is exactly what
  its `__init__` exports and `import odfa11y` exposes only `__version__`. `remediate_odt`,
  `RemediationOptions`, `normalize_paragraph_spacing`, `load_remediation_config`,
  `AuditReport`, `Issue` and `run_verapdf` are replaced by `remediate` with typed operations,
  `load_config`, `Report`, `Finding` and `validate_pdfua`. Expected failures are now
  `odfa11y.errors` exceptions instead of `ValueError`, `RuntimeError` and `KeyError`.
- **Command line.** `verify`, `verify-pdf`, `normalize-spacing` and `export-pdfua` are gone
  (use `audit`, `remediate` with `[spacing]`, and `export`). Every remediation flag
  (`--title`, `--language`, `--linkify`, `--table-header`, `--alt-map`, `--target-version`, …)
  and `--schema PATH`/`--manifest-schema PATH` were removed: decisions live in one TOML
  file. `pipeline` now takes `--config` and `--output-dir` and publishes an evidence
  directory instead of writing loose files.
- **Configuration.** `document.target_version` is now `document.odf_version`, and omitting
  it keeps the declared version; 0.1.0 silently relabelled every document as 1.4. New
  `[spacing]` and `[fidelity]` tables.
- **Selectors fail closed.** A table name, graphic key or spacing reference that matches
  nothing now fails the run (0.1.0 skipped it silently), as does a header-row count that
  conflicts with existing header rows. `remediate` refuses a destination that is the source.
- **Report format.** JSON reports are `{"format": 1, "kind", …, "findings"}`: `issues`
  became `findings`, the boolean `fixable` became `remedy` (the configuration key that
  holds the decision), and `audit` of several files returns an array. `ODF900`/`ODF901`
  merged into one warning `ODF900`; `ODF001`–`ODF003` now flag *inconsistent* version
  declarations instead of "not 1.4".
- **veraPDF selection.** `--verapdf` is now a plain switch (it no longer consumes the next
  argument); `--verapdf-path PATH` names the executable and implies `--verapdf`.
- **Installation.** The `dev` extra was replaced by a `dev` dependency group, and
  `pillow` and `pypdfium2` are new runtime dependencies.

### Added

- Official OASIS ODF 1.3 and 1.4 schemas ship unmodified (digests recorded and verified);
  `audit --schema` validates against the declared version, and `remediate` refuses any
  result with a schema violation the source did not already have.
- One executor for typed, idempotent operations (`applied`/`unchanged`/`failed` per
  target), `remediate --dry-run`, atomic publication, text-preservation guard, and
  `odfa11y template` to print a commented configuration for the open decisions.
- `compare`: page, text, link and rendered-ink fidelity between two ODTs or PDFs with a
  configurable policy and diff images; see [Fidelity](docs/FIDELITY.md).
- `pipeline --output-dir`: a hashed evidence directory with run record, review sheet,
  artifacts and raw veraPDF report, and `check-evidence` to verify it;
  see [Evidence](docs/EVIDENCE.md).
- veraPDF failures are parsed into one finding per failed rule with clause, test number and
  sample contexts, and the validator's version is recorded.
- PDF structure checks for skipped or too-deep headings (`PDF012`), malformed lists
  (`PDF013`) and tables (`PDF014`), tables without header cells (`PDF015`) and link
  annotations without Link structure elements (`PDF016`), validated against real
  LibreOffice exports and veraPDF.
- `PKG007` for unsafe ZIP member names, which the writer now also refuses.
- A rule registry with severity, category and remedy, checked against `docs/RULES.md`.
- Packaging and licensing: the license expression is `MPL-2.0 AND LicenseRef-OASIS-ODF-Notice`;
  the verbatim OASIS notices ship as `odf/schemas/NOTICE.txt` in the wheel (inside the package
  and under `dist-info/licenses`) and the source archive. Release verification now rejects a
  wheel or source archive whose notice or `LICENSE` differs from the repository, or a wheel
  whose package files differ from `src/odfa11y`.
- Releases are started by a manual run of the Checks workflow on `main` (`gh workflow run checks.yml --ref main -f release=true`) instead of by pushing a tag: after the gate passes it creates a draft release targeting the tested commit, and publishing the draft creates the tag.
- Release assets include `SHA256SUMS` and a build-provenance attestation; CI rebuilds the
  distributions and requires identical bytes. A weekly dependency-advisory workflow, issue
  and pull-request templates (warning against uploading real documents).
- `py.typed`; the CI `CI gate` job and a ruleset file requiring only it.

### Fixed

- Hostile or unusual inputs: malformed `settings.xml`, encrypted ZIP members and non-executable
  tool paths now produce domain errors (and a published evidence bundle) instead of crashes;
  pdfium rendering errors are reported as tool failures.
- Linkification only touches plain prose (never existing links, annotations or alternative
  text), and spacer removal never removes paragraphs that carry markers or frames;
  the audit and the remediation share one definition of each.
- Outputs respect the umask instead of being created owner-only, and `REVIEW.md` escapes
  table cells.
- Alternative text was inserted before the image, which the ODF schema rejects; it is now
  placed where the schema allows.
- Corrupt ZIP members could escape as `zlib.error`, `EOFError` or an operating-system
  `OSError` (found by property tests, including on Windows) instead of an invalid-package
  error.
- Remediation re-serialized every XML member even when unchanged; only edited members are
  now rewritten and all others stay byte-identical.
- The synthetic test documents were not valid ODF; they are now schema-valid.

### Internal

- Package boundaries enforced by tach; ty type checking with `types-lxml`; Hypothesis
  properties (including idempotence and schema validity of operation subsets); a coverage
  floor; CI split into static, per-OS quality and integration jobs with real LibreOffice
  and a checksum-pinned veraPDF, plus Dependabot.

## [0.1.0] - 2026-10-06

- First release.
