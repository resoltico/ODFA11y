# Developing

## Clean checkout

Use the uv version required by [pyproject.toml](../pyproject.toml). The supported Python
range is declared there; [.python-version](../.python-version) selects the contributor
interpreter. The pinned build backend and [uv.lock](../uv.lock) define reproducible Python
inputs. Supported dependency ranges are not alternative lockfiles.

```sh
uv sync --locked --group audit
```

LibreOffice and veraPDF are external prerequisites for native integration. Missing tools
are preparation failures, not a passing or optional validation result. CI installs the
versions and verified hashes in [native_versions.toml](../tools/native_versions.toml)
through the Python installer helpers. See [boundaries](ACCESSIBILITY.md).

## Required checks

[tools.check](../tools/check.py) owns check commands and stops at the first failure:

```sh
uv run --no-sync python -m tools.check lint types boundaries reference unit
uv run --no-sync python -m tools.check integration
uv run --no-sync python -m tools.check build release audit
```

With both native applications installed, `python -m tools.check all` runs the full set.
The dependency `audit` stage restores no packages: it audits the locked hashed inputs
using the already-restored audit group. Local native checks require the real tools;
CI requires the native prerequisites; platform-specific skips are reported explicitly.

Use focused pytest selections while changing an owner, then run its required gates. Unit
tests use automatic workers and retain the 88% coverage gate; integration is selected by
`tests/integration/`, uses two workers and does not gate coverage. Diagnose complete relevant
failure output before retrying. Do not weaken hostile-input controls or add timing/size gates.

[Checks](../.github/workflows/checks.yml) runs static checks on Linux and unit tests,
dependency audits and real native integrations on all three platforms. Linux builds
and verifies the portable distributions once. Windows and macOS exercise that exact
wheel in their own locked runtime environments.

The macOS job waits for static, Linux and Windows verification and for a pinned
arm64 LibreOffice installer fetched on Ubuntu. The Mac verifies the installer digest
again before mounting it. This keeps the vendor download and portable packaging work
off the scarce runner while retaining platform-specific checks. **CI gate** requires
every prerequisite and native job to succeed. A cancelled or skipped job cannot
satisfy it.

If GitHub cancels or fails a runner job, rerun failed jobs in the same workflow run.
Successful producer jobs retain their outputs for that commit. Consumers use exact
artifact IDs; if an artifact expires, rerun its producer and the dependent jobs.
Local macOS evidence does not establish the other platforms' behavior.

## Architecture feedback

Run the same boundary stage as CI from the repository root.

```sh
uv run --locked python -m tools.check boundaries
uv run --locked python -m pytest -q tests/application/test_application_api.py
```

The locked Tach text check enforces exact production imports, including type-only
and lazy imports. Its single `src` root ignores Git-ignore rules so that Git-ignored
files cannot escape the production scan. Only generated Python caches are excluded.
The boundary check requires the strict settings and an explicit dependency list for
every owner. An empty list declares that the owner has no dependencies. Keep production
policy in the root `tach.toml`. The shipped
package uses checked inline typing with `py.typed`. Production `.pyi` files are refused
by source and release inventory checks.

Presentation, including `python -m odfa11y`, uses explicit imports. For qualified CLI
calls such as `api.run`, bind the facade once at module scope and access exported members
directly. Keep that module binding out of assignments and arguments. An unrelated local
parameter can use the same name within its own function body. The spellings `run`, `audit`,
`batch`, and `remediate` can collide with packages in Tach's named import resolution.
The supplemental check refuses direct dynamic import entry points. Runtime import-order
tests and installed-wheel checks exercise separate properties.

The external check validates runtime manifest hygiene. The CLI package has only the
`wcwidth` external allowance, and the standalone entry point has none. Keep nested CLI
modules in the CLI owner. Global exclusions and import renames require an approved policy.
A separate observed-import check requires a nonempty external report when runtime
requirements exist. Local graph and report commands are useful when reviewing ownership changes.

```sh
uv run --locked tach show --mermaid -o /tmp/odfa11y-tach.mmd
uv run --locked tach report src/odfa11y/odf/schema.py --dependencies --external
uv run --locked tach map --direction dependents --closure src/odfa11y/odf/schema.py
```

Use text output for the verdict. Tach 0.35.3 JSON diagnostics omit unused-edge checks.
Review ownership before editing dependencies. Keep graph and map output local. Use direct
pytest selection for focused work and the full pytest suite for verification. The Tach
pytest plugin, test selection and result cache are outside the supported check workflow.

For an optional local hook, install pre-commit 4.4.0 or newer and run `pre-commit install`.
The hook checks the whole checkout, including untracked sources, and runs on deletion-only
commits. The full CI gate remains required.

## Property tests

The required unit check reports Hypothesis statistics for each property in the CI log.
It uses the deterministic `required` profile, with 200 examples per property, all
health checks enabled, and a reproduction blob on failure. Use the five-example
`smoke` profile for iteration. To reproduce a property failure, use the locked
Hypothesis version, replay the blob, and commit a minimal regression example for a
confirmed defect.

The [weekly exploratory workflow](../.github/workflows/hypothesis.yml) runs the same
properties on Tuesdays at 05:31 UTC, with up to 1,000 non-deterministic examples each.
It has a five-minute job limit and retains the statistics log and JUnit results for
seven days, including on test failure. Its example database lives on the runner for
that job. Inspect the weekly job for failing examples, health checks, discarded
inputs, and missing expected outcome events. This job is outside the required PR gate.

## Generated references

```sh
uv run --no-sync python -m tools.generate_reference
uv run --no-sync python -m tools.check reference
```

One generator derives CLI/options, rules, plan fields, schemas, glossary and the
[native capability probe catalogue](CAPABILITIES.md) from their code owners. Generation
does not run native tools. Use `odfa11y --json doctor` to measure the actual installed
tools; retain the result with the document qualification evidence.

## Native document fixtures

[One corpus](../tests/corpus/README.md) has one manifest with family/purpose tags, observed
producer identities, hashes and expected outcomes. Authoring inputs and stored native output
serve different roles. Hashes identify bytes; independent semantic and hostile-input controls
establish behavior. All content must be invented.

Use [tools.build_corpus](../tools/build_corpus.py) to produce selected artifacts in a new
output directory. It uses ordinary conversion where available and trusted repository BASIC
modules in private disposable profiles where native application services are required.
It never updates the manifest or preservation expectations. Inspect native output, XML,
schema results and relevant controls before deliberately replacing a fixture. Retain unrelated
fixture bytes and the preservation inventory.

Shared constructors live in `tests/fixtures`; tests follow their source owners. Record tests
call `assert_record_schema` explicitly. Hypothesis' deterministic required profile is the
qualification default; the smoke profile is for iteration only. Failed/abrupt process tests
may retain useful scratch evidence; these settings are not an operating-system sandbox.

## Packaging

`tools.check build release` uses the pinned backend, checks distribution metadata/resources
and notices, rebuilds from the extracted source archive byte-for-byte, then verifies an
isolated installed wheel with locked hashed runtime dependencies. The
[root-only examples](../tools/core_examples.py) run outside the checkout under that installed
interpreter, with import and normative-schema provenance checks. The release gate also
invokes the installed console script and module outside the checkout and resolves the
CLI envelope's payload schemas from the wheel without network access.

The sdist contains build metadata, README, project/commercial/third-party notices and
runtime source/resources. Contributor tests, tools, CI files, locks and docs are checkout
inputs and do not ship in it. For the exact release's full source and build inputs, use its
tagged repository archive; see [source availability](../PROJECT-NOTICE.md#source-for-a-release).
In a Git checkout, the index selects source paths and the working tree supplies their
bytes. Build and release verification read only the inputs selected by the distribution
include roots. Resolve and stage any unmerged selected path before qualifying. Stage
intended additions and deletions or use a clean checkout of the intended release snapshot.
Untracked files are excluded from the build inventory. Contributor documentation checks
can still require the whole inventory. `[project].version` is authoritative. Changing it
is a separately authorized release action. See [Releasing](RELEASING.md).

When `tools.check release` requests notes, `CHANGELOG.md` is an additional resolved
input. It stays outside the distributions. The release checker uses the selected
changelog bytes and project version, then writes notes atomically after the rebuild
and installed-wheel checks pass. Choose a separate notes path away from the inputs
and artifacts, including the lockfile and installed-wheel example. Artifact-only checks
do not read the changelog unless notes are requested. Use the dedicated `release` stage
for `--notes-output` or `--draft-bundle`. Choose one output mode and complete other
requested checks first. Qualification captures one regular wheel and source archive
and uses those bytes for inventory, rebuild and installation. `--draft-bundle` publishes
the pair, `release-notes.md`, `SHA256SUMS`, and the local `qualification.json` together.
Preserve the printed identity for local preflight and the subsequent release checks.

## Audit hygiene

```sh
actionlint
uv run --no-sync zizmor --offline --persona pedantic --no-ignores --strict-collection .github/workflows
uv run --no-sync python -m tools.check audit
gitleaks git --redact --ignore-gitleaks-allow
```

Advisory scans describe their database at that time. Inspect intended publication contents,
exclude third-party environments/caches and never publish private documents or credentials.
