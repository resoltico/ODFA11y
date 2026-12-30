# Architecture

Ten layers separate source meaning, transport, orchestration and presentation. Every
production dependency between owners requires an explicit declaration in [tach.toml](../tach.toml).
Dependencies point down or follow declared same-layer collaborations.

| Layer | Owners | Responsibility |
| --- | --- | --- |
| L0 foundation | `errors`, `status`, `progress`, `glossary`, `targets`, `contracts`, `capture`, `publish`, language tags/version | Shared meanings, validated contracts, identity and durable publication. |
| L1 infrastructure | `odf`, `native`, `pdf.reading` | Storage, names/styles/resources, bounded native processes and PDF consumption. |
| L2 model | `rules`, `decisions`, `report`, `plans` | Rules, typed answers/targets, producer facts, plans and machine formats. |
| L3 checks | `concepts`, `pdf` | Cross-family source semantics, preservation, PDF structure/validation/fidelity. |
| L4 families | `families` | Eight frozen specs, audits, kinds, edits and doctor-only experiments. |
| L5 workflows | `audit`, `remediate` | Source questions, decision compilation and guarded in-memory candidates. |
| L6 runs | `run`, `batch`, `evidence` | Artifact-dependent stages, immutable records/review and generic bundles. |
| L7 application | One module per use case, `Tools`, `NativeTools` | Public preparation, required tools, captures and result contracts. |
| L8 facade | `odfa11y.api` | Explicit product API and typed outcomes. |
| L9 presentation | `cli` | Arguments, exit codes, text, terminal escaping, progress display and one output writer. |

The closed facade tier is the CLI's only route to product code. One presentation owner
covers the entire CLI package, including nested modules. The standalone entry point is
the other owner and delegates to the CLI. The CLI can import `wcwidth` for terminal
layout. The entry point has no third-party imports. Families never import one another;
concepts never import families. PDF and native packages never import each other. Lower
layers never import application. Scoped denies protect these relationships independently
of declared dependencies. The graph rejects cycles, undeclared imports and unused edges.

Named Tach interfaces match literal `__all__` exports. Family facades expose their own
measurement types and Writer exposes the table targets used by semantic tracing. The
plans facade exposes source bindings, plan parsing and rendering, fidelity policy and
the contracts consumed by schema generation. The run exchange layer assembles the
portable measurement union. A separate static check verifies production file ownership
and qualified facade access. The package initializer exposes the version only. Fresh-interpreter tests verify import order.

## Source and decisions

A use case captures each input once into a private directory and opens one `OdfDocument`.
Cached trees preserve validated structure. Full content checkpoints include namespace
bindings and invalidate derived analyses after mutation; storage changes behind a cached
tree refuse. The [model](../src/odfa11y/odf/document.py) owns this lifetime.

`FamilySpec` supplies its audit, kinds, export contract, language access and doctor probes.
A single style resolver takes explicit scope/family; [XML names](../src/odfa11y/odf/names.py)
have one owner. `DecisionKind[A]` owns the answer, direct edit, target domain and resolved
rules. Questions are created with raised findings. Concept/family analyses compose observed review topics;
the orchestrator does not replace them with a tag-only selection. Target domains own enumeration,
resolution and fingerprints; content answers remain target-bound.
`remediate/catalogue.py` composes family/common kinds and loads plans against that catalogue;
`plans/` contains the model, codec and fidelity contract without workflow imports.

Edits return outcomes plus an `Allowance`. One
[preservation proof](../src/odfa11y/concepts/preservation.py) masks only those declared effects.
Protected/opaque content and schema-regression controls remain independent. The executor
returns a guarded `Candidate` or refusal without capturing or publishing. Application
publication is explicit; low-level editing does not implicitly execute those guards.

## Runs and native transport

Preparation loads/binds plans and resolves required tools before user output. A source audit
establishes the readable-source artifact. Each field in `RunState` has one producer. The
[stage table](../src/odfa11y/run/stages.py) declares minimum profiles and required artifacts;
failed finding gates retain artifacts, while refusals supply none. Records are derived at
the end using the provenance captured during preparation. Batch item preparation
failures appear in the summary as errors.

Ordinary processing is invocation-scoped. The application opens no global
database and runs no background service. Private captures and in-memory caches
live for their owning operation. Plans, evidence, and detached reviews persist as
explicit files. Batch resume is opt-in and reconciles the journal beside the chosen
evidence. The journal binds the inputs, settings, launcher identities, captured
provenance and run contract before earlier evidence can be reused.

Native runners receive resolved executable/identity values. The veraPDF adapter requires
EOF on validator stdout before forced cleanup and enforces the report byte limit. PDF code
parses those complete XML bytes independently. Stderr supplies bounded diagnostic text.
Version probes require complete capture of both streams. LibreOffice conversion writes
to a private output slot and supplies bounded stdout and stderr diagnostics. The workflow
captures that file and admits it only if the PDF reader finds readable structure and at
least one page within its limits. Subsequent inspection uses the admitted bytes.
Family experiments compose native and PDF observations, run only in doctor and never gate
document runs or share a batch cache.

Run and batch preparation capture the standard locale environment settings, including
unset values, and apply them to both native version probes, LibreOffice export and
veraPDF validation. Native commands use the same selected absolute launcher through
discovery and execution. Version identification requires successful exit and complete
output with one unambiguous product version. On Windows the LibreOffice probe reads
the executable's ProductVersion metadata. veraPDF validation still checks the
independent report model, version and job identity. Locale availability and fallback,
loaded renderer libraries, operating system and Java configuration, and installed fonts
remain host inputs. Doctor observes the Java candidate. Run records describe PDF fonts
when inspection supports it. Neither observation establishes the complete loaded runtime.
On POSIX, LibreOffice export uses a temporary XDG cache and preserves its regular
font and configuration lookup. The operating system or native tools can use other
host caches. These boundaries establish neither sandboxing nor cross-host byte determinism.

All PDF stream access goes through the bounded reader. One Form walk and shared object
helpers feed typed inspection results; fidelity retains immutable snapshots and declared
image artifacts. Incomplete or malformed inspection never becomes a clean measurement.

## Delivery

`publish.py` owns staged writes, sync and explicit replacement/no-clobber policy. Generic
evidence publishes declared artifacts and its manifest owns their hashes. The run ledger
records stage facts and artifact roles. The same review policy derives the obligations shown
in `REVIEW.html` and used by offline verification. The ledger projection joins admitted
artifact roles, stage outcomes and review obligations. The application supplies the
[offline HTML adapter](../src/odfa11y/evidence/review_sheet.py) to the run publication
boundary so the sheet is sealed in the same transaction. The HTML adapter has no access to
the terminal, and the ledger and question builders have no dependency on either renderer.
Supported records use the annotated
contract engine for serialization and [schemas](SCHEMAS.md). The CLI renders projections
of those records and maps typed outcomes to process exits.

[Development](DEVELOPING.md) describes the one corpus, check entry point, clean minimal
builds and installed-wheel qualification. [Accessibility](ACCESSIBILITY.md) owns guard and
human-acceptance limits; these mechanisms do not sandbox native applications.
