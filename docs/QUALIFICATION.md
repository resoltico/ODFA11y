# Qualify a publication toolchain

Use the [required checks](DEVELOPING.md#required-checks) and
[release procedure](RELEASING.md) to qualify a build. For an individual document,
run [`doctor`](CAPABILITIES.md) in the intended environment and verify the actual
export and evidence. A probe measures one specimen on one toolchain. It cannot
replace the checks on the document you intend to distribute.

## Record the environment

Keep the package or image digest, operating system and architecture, executable
versions and identities, locale, font inputs, PDF target and measured results.
A launcher digest identifies that launcher. Record the Java runtime and loaded
native dependencies separately where those facts are available. Doctor reports
the available Java candidate independently of exporter and validator identities.
Use the [pinned CI inputs](../tools/native_versions.toml) for CI reproduction and
the [workflow settings](WORKFLOW.md#inspect-workflow-settings) to establish which
tools a specific profile requires.

## Native target boundaries

- PDF/UA-1 is the default native export target. Native application support
  depends on the [document family](ACCESSIBILITY.md#document-families).
- Writer PDF/UA-2 production export is qualified on Apple Silicon macOS with
  LibreOffice 26.8.4.1. The recipe uses PDF 2.0 without exported outline bookmarks.
  Verify the retained candidate with veraPDF.
- Standalone PDF audit can request PDF/UA-1, PDF/UA-2 and WTPDF validation.
  Native WTPDF export is unqualified. Built-in inspection reports observed PDF
  structure separately from the profile-specific validator.
- Ordinary native Writer table tracing and real PAC use are unqualified.
  Review tables in the actual PDF and reader.

On a fresh veraPDF installation, run `verapdf --version` once with the same user and environment
that will run the parallel jobs.
The [pinned installer](../tools/install_verapdf.py) initializes the defaults in one process.
See the [upstream concurrency issue](https://github.com/veraPDF/veraPDF-library/issues/1663).

Use the current application policy for profile and target eligibility. Run
`odfa11y config show` with the intended profile and target to inspect
applicability. See [PDF evidence](EVIDENCE.md) for what the retained reports prove.

## Check the reader and assistive technology

Record the candidate PDF digest, operating system, reader, assistive technology
and versions, reviewer, observed results and unresolved issues. Exercise these
steps where the corresponding content exists.

1. Open the PDF and inspect its announced title and document language.
2. Navigate by heading and check reading order across columns and page breaks.
3. Navigate graphics and links. Confirm the announced alternatives and destination context.
4. Traverse a table by cell in both axes. Check the headers announced for representative data cells.
5. Apply high contrast or turn off colour distinction. Check that cues and review differences remain usable.
6. In the offline review, use the skip link and navigate headings, stage groups, the checklist and the candidate link.

Keep validator verdicts, keyboard navigation, accessibility-tree observations and
spoken announcements separate. Spoken review with VoiceOver, Narrator and NVDA
remains unqualified. Record unavailable combinations explicitly.

## Changes that require fresh evidence

Changing the Python floor, native applications, architecture, fonts or profiles
changes the qualification inputs. For native pin updates, verify the upstream
archive digest and actual installation on its intended platform. Preserve the
positive and negative probes for the affected behavior. See
[repository settings](RELEASING.md#repository-settings) for live policy verification.
