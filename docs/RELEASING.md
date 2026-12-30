# Publication and releases

`[project].version` in [pyproject.toml](../pyproject.toml) is the package-version authority.
Runtime reporting derives installed distribution metadata. After changing the declaration,
run `uv lock` and `uv sync --locked` to refresh the lockfile/editable environment.
Record release outcomes in `CHANGELOG.md`; retain Unreleased and use a dated matching
version section for release notes. The release gate reads that section from the resolved
changelog snapshot. For a draft, it publishes the notes, qualified distributions, and
checksums together after artifact qualification. Standalone notes export uses a separate
path outside the selected inputs and verified artifacts.

## Repository settings

Source files describe required settings; they do not establish the live GitHub state.
Before release, verify:

- Private vulnerability reporting and secret scanning/push protection are enabled where
  available. Release-tag creation/modification is restricted to the maintainer, and
  *Immutable releases* protects published tags/assets.
- The GitHub environment named `release` has a required maintainer reviewer. The draft job
  uses this environment; it waits for review only when that protection is configured.
- The default branch requires exactly **CI gate**. This job waits for static analysis,
  full platform verification jobs and fails unless every required job succeeds,
  including rejection of skipped/cancelled results.
- The repository description agrees with `[project].description`, rather than a separate
  manually maintained description authority.

[.github/rulesets/default-branch.json](../.github/rulesets/default-branch.json) declares
the branch ruleset. Import it under *Settings → Rules → Rulesets → Import a ruleset*, or
use `gh api repos/OWNER/REPO/rulesets --input .github/rulesets/default-branch.json` when
authorized. A test checks its required check against the workflow gate. Other repository
protections still require direct inspection; this file does not configure release tags,
environments, immutable releases or private reporting.

GitHub release creation uses the scoped workflow token and needs no package-registry
credentials. Repository settings changes require corresponding authorization.

## Qualify the release inputs

Inspect intended files, including hidden paths, for private documents, reports, environment
files, credentials, virtual environments and build outputs. `.gitignore` limits accidental
staging; it does not sanitize committed content. The release workflow runs the
[required development checks](DEVELOPING.md#required-checks) and
[audit hygiene scans](DEVELOPING.md#audit-hygiene) on the exact release commit.
Local results do not establish hosted-platform behavior.

Dependency/tool constraints and the lockfile define Python inputs. Native installer pins,
checksums, runner selection and cache policy are declared in
[native pins](../tools/native_versions.toml) and [Checks](../.github/workflows/checks.yml). Some native/runner inputs follow their configured
current distributions; a Python lockfile does not freeze the complete toolchain.
The [Linux LibreOffice installer](../tools/install_libreoffice.py) retries a redirected mirror's HTTP 403 once at a listed mirror using the same pinned SHA-256.

## Start a release

Merge the intended package version and matching dated changelog section to `main`, then
dispatch the release workflow once. It qualifies that exact commit before creating a draft;
there is no separate manual preflight gate run. Automatic pull-request/main checks may also
run, but their build outputs are not substituted for the release workflow's tested assets.

Dispatch:

```bash
gh workflow run checks.yml --ref main -f release=true
```

The equivalent UI is *Actions → Checks → Run workflow*, selecting `main` and **release**.
Only manual dispatch on `main` with that input creates a draft. Pushes, tags, pull requests
and other manual runs run checks without starting a release.

## What the workflow does

The same [Checks workflow](../.github/workflows/checks.yml) qualifies and creates the draft:

1. Run static/security gates, per-platform tests and required real LibreOffice/veraPDF
   integration. **CI gate** requires all those job groups to succeed.
2. Run `tools.check build release` once on Linux: inspect the minimal source archive and wheel, rebuild
   the extracted source byte-for-byte and verify an isolated installed wheel outside the
   checkout with locked/hashed runtime dependencies and the public API examples.
3. Preserve the tested Linux distributions by immutable artifact ID. Windows and
   macOS use that pair for installed-wheel checks. The draft job uses the same ID
   for its reproducibility check after the full gate. Failed-job reruns retain
   successful producers within the same workflow run.
4. Validate package metadata, resources, notices and exact minimal distribution inventory
   with the dedicated `tools.check release` stage and `--draft-bundle` in a clean release
   checkout. The gate checks for changes to the original paths and commits the captured
   pair, `release-notes.md`, `SHA256SUMS`, and the local `qualification.json` together.
   The qualification receipt binds the package version, exact notes and distribution
   checksums. The gate returns its content identity after committing the bundle.
5. Preflight the local bundle against the identity returned by qualification and the
   release tag derived from the tested checkout. The workflow retains that identity for
   each subsequent release check. Bundles without a qualification receipt must be rebuilt
   with the current gate.
6. Require the exact tag and release to be unused before attestation. The local bundle
   must still match the preserved identity before the GitHub query and again before
   attachment. Attestation covers the two distributions. The qualification receipt stays
   local, and the public `SHA256SUMS` covers the two downloadable distributions.
7. Create a draft targeting the tested full commit SHA with the exact notes, distributions
   and checksums. Re-query its identity and asset inventory, then download every asset and
   compare bytes with the preserved files. The verifier requires the tag to remain absent
   while the release is a draft.

The draft job requires **CI gate** and the configured `release` environment. It alone gets
repository-write and attestation permissions. Attestation failure must be resolved rather
than bypassed. CodeQL default setup and the scheduled Dependency audit are separate
repository/security controls; they are not additional jobs inside **CI gate**.

Consumers can verify downloaded assets with:

```bash
gh attestation verify FILE --repo resoltico/ODFA11y
sha256sum --check SHA256SUMS
```

Preserve the tested commit identity and successful workflow run. To recreate the draft
bundle locally after the job ends, download the qualified `release-distributions-attempt-*` artifact
from the successful producer attempt
into `dist/` in a clean checkout of that commit. Run
`tools.check release --draft-bundle DIRECTORY` in the locked environment and preserve
the `identity=…` value it prints. Use that value to preflight and verify the bundle.

## Publish the reviewed draft

Publication requires separate maintainer authorization. The matching changelog section in
the tested commit is the notes authority; commit history is not a release-note generator.
Immediately before authorized publication, substitute the tested full commit SHA and
preserved draft bundle path:

```bash
uv run --no-sync python -m tools.github_release draft OWNER/REPO vVERSION \
  --target TESTED_COMMIT_SHA --bundle /path/to/release-draft \
  --expect-identity QUALIFIED_IDENTITY
```

The verifier checks the preserved identity and requested tag before querying GitHub. Provenance uses
its separate attestation check. After successful verification and authorization, publish
through GitHub. Run the same
command with `published` afterwards. It requires exact assets/notes and a lightweight or
peeled annotated tag pointing to the tested commit. Draft verification alone does not
establish publication; query/download failure leaves the state unverified.

To correct an unpublished draft, verify its draft status and target first. With explicit
authorization, delete the draft and any unpublished tag created for it, commit the
correction and rerun full qualification. The uniqueness gate refuses existing drafts;
rerunning does not replace them. Do not edit notes independently in GitHub or change a
published tag, release or asset. Published corrections require a new version. Draft/tag
deletion and publication require corresponding authorization.

## Verify the PyPI handoff

The [PyPI workflow](../.github/workflows/pypi.yml) and
[GHCR workflow](../.github/workflows/ghcr.yml) share an acquisition step. It downloads the
wheel, sdist and public `SHA256SUMS` into private staging, verifies each against the
immutable stable release, and compares the receipt with the exact distribution bytes.
The final directory appears in one operation after all checks pass and contains only
the two distributions. PyPI hands both files to its publisher. The OCI build takes the
verified wheel. An interrupted download or failed verification leaves the destination
free for a retry.

With `publish` left off, the PyPI workflow prepares the distributions without requesting
a publishing identity. Run the same preparation locally with Bash, Python 3.11 or newer,
and an authenticated GitHub CLI with `release verify-asset` support:

```sh
bash tools/prepare_registry_assets.sh resoltico/ODFA11y vVERSION /path/to/new-dist
```

Publishing requires separate authorization, a `pypi` GitHub environment with required reviewers,
and a PyPI Trusted Publisher configured for `resoltico/ODFA11y`, `pypi.yml` and that
environment. Configure its protection rules before enrolling the publisher.
The wheel remains available directly from the immutable GitHub release.

## Build the native container locally

Use a verified wheel in `dist/`, a Buildx builder with the OCI exporter, and the
repository checkout matching the wheel. The image is Linux amd64. The Dockerfile
pins the Python base and uv images, a Debian package snapshot, and the shared
LibreOffice and veraPDF installers. The snapshot supplies Java, headless system
libraries and Liberation fonts.

```sh
bash tools/build_oci.sh odfa11y:local /path/to/odfa11y.oci.tar
docker load --input /path/to/odfa11y.oci.tar
bash tools/smoke_image.sh odfa11y:local
```

The OCI export includes an SBOM and BuildKit provenance. The smoke check uses the real container entrypoint to probe the CLI contract,
inspect the source via root JSON and retain SARIF findings on a strict gate failure.
It also runs the installed sample through native export, validation and evidence
verification without network access. For an audit, mount the source directory read-only and redirect JSON
to a caller-owned file.

```sh
docker run --rm --platform linux/amd64 --network none --read-only \
  --tmpfs /tmp:rw --tmpfs /work:rw,mode=1777 \
  --volume "/absolute/input:/source:ro" IMAGE_AT_DIGEST \
  --json audit --schema -- /source/document.odt > audit.json
```

The [GHCR workflow](../.github/workflows/ghcr.yml) prepares and retains the verified OCI
archive from an immutable release that includes the container recipe. The separately
authorized publish job requires the `ghcr` GitHub environment with required reviewers.
Use an independently managed
positive packaging revision for each image and reference the published digest when
consuming it. The [reusable audit workflow](../.github/workflows/audit-document.yml)
requires callers to pin both the workflow commit and the matching image digest. It
probes the image under the same confinement before retaining any report. Images
without discovery schema 1, the `odfa11y-cli/4` family, and the requested audit capability are refused.
JSON requires `audit-result/4` and SARIF requires `sarif-stdout/2`. Other well-formed capability entries may vary. The workflow retains
validated SARIF by default and propagates the audit exit, including ordinary findings.
It uploads no empty or malformed transport output. Pass `format: json` to retain
full audit details, including potentially private source content. Apply the repository's artifact access policy before selecting JSON. Callers
can send the SARIF artifact to their authorized code-scanning workflow.
