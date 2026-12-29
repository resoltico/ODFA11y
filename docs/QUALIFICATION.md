# Qualify a publication toolchain

Run the development checks against the locked environment and the operating systems and
architectures offered by the release. Treat the observed executable version, launcher digest,
and package or image digest as separate observations. A launcher hash says nothing about a
wrapper's later resolution of a Java runtime or application payload. Doctor reports the available
Java candidate and its version independently. Locale and fonts also influence rendering.

PDF/UA-1 remains the default native target. Writer PDF/UA-2 is enabled for production validation
on Apple Silicon macOS with LibreOffice 26.8.4.1. The qualified recipe uses PDF 2.0 without exported
outline bookmarks. The bookmark-producing configuration failed the PDF/UA-2 structure-destination
check on the authored Writer specimen. Verify every exported document with the pinned validator.
The standalone WTPDF specimens use separately authored declaration metadata. Native WTPDF export
remains unqualified. The namespace walker resolves explicit PDF 2.0 role maps and
reports unmapped roles. In JSON, the `pdf-structure` fact's `role_map` field contains
the legacy root `/RoleMap` entries. The separate `pdf-namespace-roles` fact lists
reachable namespaced tags with their namespace identifiers and resolved roles.
A null resolved role means the tag could not be resolved. The built-in checks do not
claim the entire PDF 2.0 containment
model; the profile-specific validator supplies additional conformance evidence.
[ISO 32000-2 document interchange and namespace errata](https://pdf-issues.pdfa.org/32000-2-2020/clause14.html) [LibreOffice PDF parameters](https://help.libreoffice.org/latest/en-US/text/shared/guide/pdf_params.html)
[PDF declarations and corrected WTPDF identifiers](https://pdfa.org/declarations/)

## Reader and assistive-technology qualification

Keep a separate record of the PDF digest, operating system, reader, assistive technology and
versions, reviewer, observed results and unresolved issues. Exercise these steps for content
present in the specimen.

1. Open the PDF and inspect its announced title and document language.
2. Navigate by heading and read across columns and page breaks. Check reading order.
3. Navigate graphics and links. Confirm the announced alternatives and destination context.
4. Traverse a table by cell in both axes. Check the headers announced for representative data cells.
5. Turn off colour distinction or apply high contrast. Verify that cues and review differences remain usable.
6. In the HTML review artifact, navigate headings, the stage table and local links by keyboard.

An unavailable combination remains unqualified. A passing validator verdict and a keyboard script
are distinct observations from what a reader announces.

## Refresh and backport procedure

The repository maintainer reviews dependency update proposals, native pin changes, and workflow
permissions. The proposed Dependabot configuration covers uv and Actions. Each native pin
change requires checksum verification, actual installation on its intended platform and a rerun of
the positive and negative probes. Compare the read-only branch and immutable release settings
with `python -m tools.check_repository_drift`. The scheduled dependency-audit workflow
also checks public branch and release policy. Its read-only GitHub token cannot
establish bypass policy when GitHub omits that field. Use the full check with an
authorized account to verify bypass actors.

The tested stable line is the qualification reference for a replacement build. Treat changes to
the Python floor, native major versions, architecture, fonts or profiles as fresh qualification
inputs. For a security fix, assess the affected release and supported tool combinations, select the
smallest eligible correction, rerun its gates, and publish a new immutable version only after
maintainer approval. Current evidence applies to the measured versions and platforms.

## Local follow-up evidence

The [machine-readable qualification record](qualification.json) describes the measured
development artifacts and leaves the unavailable qualification environments explicit.
The recorded OCI image pairs with the earlier `ca5022…` wheel. The independently
rebuilt `d6da61…` wording follow-up wheel has separate macOS and wording evidence,
with no measured OCI image for that wheel.
The review-contract cutover pairs the `c43f98…` wheel with a fresh `3063fd…` OCI
index. Its macOS checks cover both directions of the evidence cutover using Writer
PDF/UA-2 bundles, and its offline Linux amd64 emulation passed the PDF/UA-1 smoke.
The bounded evidence follow-up pairs the `d0c3ca…` wheel with the `d0ba41…` OCI
index. Its controls include Writer evidence at the size boundary, mixed contrast
groups, and opening grouped wording observations by keyboard in Chrome on macOS.
The invocation provenance follow-up pairs the `72ac49…` wheel with the `209957…` OCI
index. Real macOS Writer controls exercised matching and changed-locale batch
resumes, LibreOffice cache cleanup, and a private report failure after evidence
publication. The offline Linux amd64 smoke used the same wheel.
The native launcher follow-up pairs the `ac6ae0…` wheel with the `2733e8…` OCI index.
The macOS controls cover CLI and configuration paths, PATH selection, locale in
both native probes, and the text and JSON outcomes of a failed private report write.
The version-probe follow-up pairs the `e0c78e…` wheel with the `627b1e…` OCI index.
Real macOS probes cover genuine banners with unrelated diagnostics as well as failed,
truncated and contradictory output. The Windows ProductVersion checks use a simulated
adapter. The offline Linux amd64 smoke used the same wheel.
The validator stdout follow-up pairs the `a25e2c…` wheel with the `8c8e54…` OCI
index. On macOS, standalone audit and Writer PDF/UA-2 production refused XML capture
without stdout EOF. Complete reports still yielded compliant and noncompliant verdicts.
The offline Linux amd64 smoke exercised PDF/UA-1.
The validator artifact follow-up pairs the `2ebf07…` wheel with the `31883f…` OCI
index. On macOS, the controls retained a previous destination after a staged empty
PDF and refused a mixed report, a conflicting verdict, and changed candidate bytes.
An untouched Writer PDF/UA-2 bundle verified without native validation.
The detailed findings follow-up pairs the `5f5a46…` wheel with the `545cef…` OCI
index. On macOS, the controls refused zero-page native output before replacement
and verified genuine Writer PDF/UA-2 noncompliance as complete and blocked.
A changed rule clause failed completeness with the same verdict and failed-rule count.
The sealed-ledger follow-up pairs the `953103…` wheel with the `1c0a9d…` OCI index.
Real Writer PDF/UA-2 evidence verified offline. A zero-page injected exporter and a
genuine report for the wrong PDF were refused. On a real noncompliant report, one
displayed failed check represented four declared failures. The typed ledger preserved
that total and the actual native exit. The offline PDF/UA-1 container smoke used the
byte-identical wheel, and local OCI transfer preserved the runtime and attestation manifests.
The remediation and batch recovery follow-up pairs the `b90476…` wheel with the
`e53073…` OCI index. A real Writer PDF/UA-2 item was interrupted before promotion.
Resume verified and promoted the original sealed bytes against the saved manifest
receipt. Source-only checks covered applied and unchanged edits, unanswered and
declined questions, and offline rejection of a contradictory remediation record.
The remediation invariants follow-up pairs the `a5291a…` wheel with the
`902553…` OCI index. Offline verification refused conflicting target scope,
regression totals and edition claims. An actual ODF 1.2 to 1.4 run verified
with an unmeasured source count, and a copy claiming a measured source count
failed completeness. The Writer PDF/UA-2 recovery control retained its exact
staged bytes through promotion under the current journal contract.
The schema observation follow-up pairs the `10562a…` wheel with the
`69bfb8…` OCI index. A measured Writer title edit used one whole-schema pass
before the edit and one after it. Offline verification refused a count that
contradicted source audit diagnostics and a candidate schema edition that
contradicted the retained ODF declaration. Both controls retained the original
candidate bytes and passed manifest and wire checks.
The schema diagnostics follow-up pairs the `08b850…` wheel with the
`2325ba…` OCI index. Strict run and strict standalone audit agreed on the
retained Writer schema warning. A real PDF/UA-2 production specimen required
the corresponding advisory exception in synthetic detached review. The
malformed MathML specimen retained eight samples from 72 measured diagnostics
in both reports and verified offline.
The concurrent schema validation follow-up pairs the `a5d336…` wheel with the
`944b6f…` OCI index. On macOS, 840 parallel public audits and 144 parallel
strict runs matched their serial controls. Focused cases also exercised ODF
manifest and MathML checks. These measurements cover independent documents.
The explicit architecture boundary follow-up pairs the `6ce8ab…` wheel with the
`bdb850…` OCI index. Command subprocesses preserved exits 0 through 4 and
the numeric SARIF invocation exit. Installed examples and native macOS integration
passed, along with offline production PDF/UA-1 using the embedded wheel.
The independent PDF/UA-2 fixture resolved its custom paragraph to `P`. An actual
reviewed Writer link retained the expected alternative and produced trace evidence
with the reviewed target fingerprint and PDF object numbers. A second native
export changed that alternative and failed the semantic check.

The style-growth fixture uses described Writer frames with distinct automatic
styles. At 100, 200, 400, 800 and 1,600 frames, the audit indexed 300, 600, 1,200,
2,400 and 4,800 styles across its read-only passes. The largest fixture occupied
289,461 source bytes and produced 4,193 JSON bytes. The local process peak was
77,905,920 bytes RSS. Fixture creation, source capture and audit, and report
serialization were measured separately. These inputs establish observed growth
and are separate from parser size limits or a qualified document capacity.
