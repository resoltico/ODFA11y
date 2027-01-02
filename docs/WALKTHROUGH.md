# Worked source-to-evidence examples

## Installed-wheel source-only walkthrough

Use the [installed release](../README.md#start-here) in a fresh working directory.
This example needs no LibreOffice, veraPDF or Java.

On Windows, first [download and verify the release wheel](../README.md#start-here).
Use PowerShell to install that wheel into a fresh environment and call the installed executable:

```powershell
$demo = 'C:\path\to\new-wheel-demo-environment'
$wheel = 'C:\path\to\downloaded\odfa11y-0.10.0-py3-none-any.whl'
$work = 'C:\path\to\new-wheel-demo'
py -3.15 -m venv $demo
& "$demo\Scripts\python.exe" -m pip install $wheel
New-Item -ItemType Directory -Path $work
Set-Location -LiteralPath $work
$odfa11y = "$demo\Scripts\odfa11y.exe"
& $odfa11y example copy 'first-run.fodt'
& $odfa11y plan create --output 'reviewed.toml' -- 'first-run.fodt'
```

With a POSIX shell, open a fresh working directory and activate the demo
environment. Copy the bundled flat Writer source with the installed command.

```sh
odfa11y example copy first-run.fodt
odfa11y plan create first-run.fodt --output reviewed.toml
```

The example has valid ODF 1.4 markup and one finding, a missing document title. Within
the metadata question, replace `unanswered = true` with this reviewed answer:

```toml
title = "Garden volunteer orientation"
```

```sh
odfa11y plan check first-run.fodt reviewed.toml
odfa11y remediate preview first-run.fodt --plan reviewed.toml
odfa11y run first-run.fodt --plan reviewed.toml --output-dir evidence --profile source
odfa11y evidence verify evidence
```

In PowerShell, invoke the last four commands with `& $odfa11y` in place of
`odfa11y`. To retain exact raw bytes on any shell, select a named output with
`--output FILE` for plans or `--sarif FILE` for SARIF.

The preview resolves `META001`. The source run retains the reviewed candidate and
the evidence records. The description and embedded image are protected content.
This example runs without LibreOffice, veraPDF or Java.

## Native example with a missing resource

The [invented report HTML](examples/report-source.html) references an unavailable
`chart.png`. Use this example to see how source changes and export refusal appear
in an evidence bundle.

## Capture the actual source

From the matching release checkout with ODFA11y and supported LibreOffice on PATH, choose a new directory:

```sh
odfa11y_work=/absolute/new-fieldtest
mkdir "$odfa11y_work"
soffice "-env:UserInstallation=file://$odfa11y_work/profile" --headless \
  --convert-to odt --outdir "$odfa11y_work" docs/examples/report-source.html
odfa11y --json audit "$odfa11y_work/report-source.odt"
odfa11y plan create "$odfa11y_work/report-source.odt" --output "$odfa11y_work/plan.toml"
```

The source contains a first structural heading at level 3, an undescribed graphic and a plain
URL. Audit reports those defects; planning succeeds and supplies their review questions.
Native output and bindings depend on the producer: generate your own plan rather than
copying illustrative fingerprints or assuming a particular template size.

A generated block contains a live identity and inert answers, for example:

```toml
# HEADING002 warning: "Heading hierarchy starts at level 3. Review the intended outline."
# h, "Sampling sites"
[decisions."heading.level"."content/heading[1]"]
# Current: {"level": "3"}
fingerprint = "339911db36884cc9"
unanswered = true
# Field level (integer; at least 1; at most 10). Intended outline level.
```

## Review answers and inspect the prediction

Copy the generated plan, then edit `reviewed.toml`. Keep the source hash and fingerprints.

```sh
cp "$odfa11y_work/plan.toml" "$odfa11y_work/reviewed.toml"
```

Answer the heading and linkification questions:

```toml
# In the existing heading block:
level = 2
# In the existing text.linkify_addresses block:
enabled = true
```

Leave the graphic unanswered until you can inspect the actual chart. Leave the marker in every other block you do not answer. Unanswered blocks make no changes.

```sh
odfa11y --json remediate preview "$odfa11y_work/report-source.odt" \
  --plan "$odfa11y_work/reviewed.toml"
```

The preview reports `HEADING002` among the remaining findings. A first heading
at level 2 still has no preceding level 1. Set the intended heading level after
reviewing the document structure. The link edit addresses its source finding.
See the [plan reference](PLAN.md) for binding and answer rules.

## Publish the guarded candidate and retain evidence

```sh
odfa11y --json remediate publish "$odfa11y_work/report-source.odt" \
  --output "$odfa11y_work/reviewed.odt" --plan "$odfa11y_work/reviewed.toml"
odfa11y --json run "$odfa11y_work/report-source.odt" \
  --plan "$odfa11y_work/reviewed.toml" --output-dir "$odfa11y_work/evidence-pdf" \
  --profile pdf
odfa11y --json evidence verify "$odfa11y_work/evidence-pdf"
```

Remediation can publish a guarded candidate while its audit retains `HEADING002`. Native
export refuses the unavailable chart resource; dependent PDF/fidelity stages have no inputs.
A run can retain a verifiable evidence bundle despite those failures. Inspect the actual
stage reasons in the failed run. Verification returns exit 0 for intact evidence and a
separate blocked distribution disposition.

Open `REVIEW.html` to read the recorded readiness and stage reasons. The printable checklist identifies tasks for the retained artifacts. Trace questions
require observations from a candidate PDF. Embed and review the actual chart in the
authoring application, then create a fresh plan for the changed source.

Without veraPDF, the production preparation control is:

```sh
odfa11y run "$odfa11y_work/report-source.odt" \
  --plan "$odfa11y_work/reviewed.toml" --output-dir "$odfa11y_work/evidence-production" \
  --profile production
```

With veraPDF unavailable, preparation exits **3** and creates no production directory.
A selected executable does not make independent validation optional. See
[profiles](WORKFLOW.md#retain-evidence) and [evidence semantics](EVIDENCE.md).
