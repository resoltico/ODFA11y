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

## Prepare and start a release

Review the complete candidate commit for unintended files, including private documents,
evidence, credentials, environments and build outputs. `.gitignore` helps with staging.
Inspect the actual diff before merging. [Native pins](../tools/native_versions.toml) and
the [Checks workflow](../.github/workflows/checks.yml) declare tool versions, archive
digests, runner selection and cache policy. The [Linux installer](../tools/install_libreoffice.py)
can retry a redirected LibreOffice mirror HTTP 403 while keeping the same archive digest.

Merge the intended package version and matching dated changelog section to `main`
through the required PR check. Then dispatch **Checks** once with release enabled.

```bash
gh workflow run checks.yml --ref main -f release=true
```

This dispatch runs all the [required checks](DEVELOPING.md#required-checks) on its
own exact checkout and qualifies the distributions it attaches to the draft.
Use the automatically triggered PR checks for merge eligibility. Separate local
preflight runs and PR-produced packages are unnecessary for this release path.
Ordinary pushes, tags and pull requests run checks only. The draft job runs only
for a release-enabled manual dispatch on `main`.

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
   attachment. Attestation and the public `SHA256SUMS` cover the two distributions.
   The qualification receipt stays in the workflow artifact outside the release assets.
7. Create a draft targeting the tested full commit SHA with the exact notes, distributions
   and checksums. Re-query its identity and asset inventory, then download every asset and
   compare bytes with the preserved files. The verifier requires the tag to remain absent
   while the release is a draft.
8. Save the verified bundle as `verified-release-draft-attempt-*` and record its
   artifact ID and expected qualification identity in the workflow run summary.

The draft job requires **CI gate** and approval from an eligible reviewer in the
protected `release` environment. CodeQL and the scheduled dependency audit are
separate repository checks. Use the same workflow run for a failed-job rerun so
its successful producer artifacts remain available. Rerun a producer only when
its output is missing or expired.

## Publish the reviewed draft

Confirm the release workflow and its **Verify created draft target and exact tested
assets** step succeeded for the intended version and commit. Check the draft's
target, notes from that commit's changelog, and exact artifact inventory. Download
the verified draft bundle from the successful workflow attempt. Read the tested
commit from that run and the expected qualification identity from its summary.
Use those recorded values for the local verifier instead of deriving an expected
identity from the downloaded bundle. This is a read-only check of the hosted
draft and needs no repeat build or qualification.

```bash
uv run --no-sync python -m tools.github_release draft OWNER/REPO vVERSION \
  --target TESTED_COMMIT_SHA --bundle /path/to/release-draft \
  --expect-identity QUALIFIED_IDENTITY
```

After successful checks and maintainer authorization, publish through GitHub. Use
`published` in place of `draft` with the same bundle to verify the exact assets and
notes and the tag's resolved commit. Confirm the release is public and immutable.
An unsuccessful query or asset download leaves verification incomplete.

For downloaded distributions, verify the checksums and build provenance:

```bash
sha256sum --check SHA256SUMS
gh attestation verify FILE --repo resoltico/ODFA11y
```

If the saved draft bundle is unavailable, you can deliberately reconstruct it.
Download the qualified `release-distributions-attempt-*` artifact from the
successful producer into `dist/` in a clean checkout of the tested commit. Run
`uv run --no-sync python -m tools.check release --draft-bundle DIRECTORY` and save
the returned identity. This recovery path reruns local artifact qualification.

To correct an unpublished draft, verify its draft status and target first. With
explicit authorization, delete the draft and any unpublished tag created for it,
commit the correction and dispatch qualification for that commit. The uniqueness
gate refuses existing drafts. Publish corrections to an immutable release under
a new version.

## Verify the PyPI handoff

The [PyPI workflow](../.github/workflows/pypi.yml) and
[GHCR workflow](../.github/workflows/ghcr.yml) share an acquisition step. It downloads the
wheel, sdist and public `SHA256SUMS` into private staging, verifies each against the
immutable stable release, and compares the receipt with the exact distribution bytes.
The final directory appears in one operation after all checks pass and contains only
the two distributions. PyPI hands both files to its publisher. The OCI build takes the
verified wheel. An interrupted download or failed verification leaves the destination
free for a retry.

With `publish` left off, the PyPI workflow prepares the distributions using
read-only GitHub access. Run the same preparation locally with Bash, Python 3.11 or newer,
and an authenticated GitHub CLI with `release verify-asset` support:

```sh
bash tools/prepare_registry_assets.sh resoltico/ODFA11y vVERSION /path/to/new-dist
```

The immutable GitHub release is the public distribution channel. PyPI promotion
is unavailable until a protected `pypi` environment with required reviewers and a
PyPI Trusted Publisher for `resoltico/ODFA11y`, `pypi.yml` and that environment
are configured. Enable publication only after maintainer authorization.

## Build the native container locally

Use a verified wheel in `dist/`, a Buildx builder with the OCI exporter, and the
repository checkout matching the wheel. The image is Linux amd64. The Dockerfile
pins the Python base and uv images, a Debian package snapshot, and the shared
LibreOffice and veraPDF installers. The image includes those applications, Java,
headless system libraries and Liberation fonts. See the [third-party notices](../THIRD-PARTY-NOTICES.md).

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
archive from an immutable release that includes the container recipe. GHCR promotion
is unavailable until a protected `ghcr` GitHub environment with required reviewers
is configured. Enable publication only after maintainer authorization.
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
