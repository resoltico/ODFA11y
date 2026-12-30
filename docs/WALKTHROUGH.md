# Worked source-to-evidence example

This example uses the supplied [invented report HTML](examples/report-source.html), unchanged.
It deliberately references an unavailable `chart.png`; a meaningful description alone cannot
establish the missing graphic or make native export safe. No result below certifies accessibility.

## Capture the actual source

From a restored checkout with supported LibreOffice on PATH, choose a new directory:

```sh
odfa11y_work=/absolute/new-fieldtest
mkdir "$odfa11y_work"
soffice "-env:UserInstallation=file://$odfa11y_work/profile" --headless \
  --convert-to odt --outdir "$odfa11y_work" docs/examples/report-source.html
uv run --no-sync odfa11y --json audit "$odfa11y_work/report-source.odt"
uv run --no-sync odfa11y plan create "$odfa11y_work/report-source.odt" --output "$odfa11y_work/plan.toml"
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

Save a separate `reviewed.toml`, retaining its generated source hash/fingerprints. This
example replaces the unanswered marker in each of these three blocks:

```toml
# In the existing heading block:
level = 2
# In the existing graphic.alternative block:
description = "Bar chart: turbidity is low at all sites."
# In the existing text.linkify_addresses block:
enabled = true
```

The description is an example human answer, not a machine assessment of an unavailable chart.
Leave the unanswered marker in every other block. Unanswered blocks change nothing; empty alternative text
is not an accepted way to express a decorative role.

```sh
uv run --no-sync odfa11y --json remediate "$odfa11y_work/report-source.odt" \
  "$odfa11y_work/reviewed.odt" --plan "$odfa11y_work/reviewed.toml" --dry-run
```

The preview publishes nothing. Changing only the first heading to level 2 leaves this finding:

```text
heading.level: remaining HEADING002
```

Changing the first heading from level 3 to level 2 does not supply a preceding level 1.
Inspect the source hierarchy and decide the correct fix; an applied edit is not proof that
its finding disappeared. The graphic description and enabled linkification address their
source findings. The [plan reference](PLAN.md) explains bindings and unanswered/stale blocks.

## Publish the guarded candidate and retain evidence

```sh
uv run --no-sync odfa11y --json remediate "$odfa11y_work/report-source.odt" \
  "$odfa11y_work/reviewed.odt" --plan "$odfa11y_work/reviewed.toml"
uv run --no-sync odfa11y --json run "$odfa11y_work/report-source.odt" \
  --plan "$odfa11y_work/reviewed.toml" --output-dir "$odfa11y_work/evidence-pdf" \
  --profile pdf
uv run --no-sync odfa11y --json evidence verify "$odfa11y_work/evidence-pdf"
```

Remediation can publish a guarded candidate while its audit retains `HEADING002`. Native
export refuses the unavailable chart resource; dependent PDF/fidelity stages have no inputs.
A run can retain a verifiable evidence bundle despite those failures. Inspect the actual
stage reasons in the failed run. Verification returns exit 0 for intact evidence and a
separate blocked distribution disposition.

Open `REVIEW.html` to read the recorded readiness and stage reasons. The printable
checklist identifies tasks for the retained artifacts, including unresolved trace
occurrences. Embed/review the actual chart
in the authoring application and generate a newly bound plan before attempting distribution.

Without veraPDF, the production preparation control is:

```sh
uv run --no-sync odfa11y run "$odfa11y_work/report-source.odt" \
  --plan "$odfa11y_work/reviewed.toml" --output-dir "$odfa11y_work/evidence-production" \
  --profile production
```

With veraPDF unavailable, preparation exits **3** and creates no production directory.
A selected executable does not make independent validation optional. See
[profiles](WORKFLOW.md#retain-evidence) and [evidence semantics](EVIDENCE.md).

## Installed-wheel source-only walkthrough

Build and qualify the development wheel from this checkout, then install it into a fresh
Python 3.15 environment. The stable GitHub v0.9.0 wheel has the same package version and
different contents. The example is available in this development wheel.

```sh
uv sync --locked --group audit
uv run --no-sync python -m tools.check build release
python3.15 -m venv /absolute/wheel-demo-environment
/absolute/wheel-demo-environment/bin/python -m pip install /absolute/checkout/dist/odfa11y-0.9.0-py3-none-any.whl
```

On Windows, run the same setup from PowerShell with a fresh virtual environment
and working directory. Call the installed executable directly:

```powershell
$demo = 'C:\path\to\new-wheel-demo-environment'
$wheel = 'C:\path\to\checkout\dist\odfa11y-0.9.0-py3-none-any.whl'
$work = 'C:\path\to\new-wheel-demo'
uv venv --python 3.15 $demo
uv pip install --python "$demo\Scripts\python.exe" $wheel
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
odfa11y remediate first-run.fodt reviewed.fodt --plan reviewed.toml --dry-run
odfa11y run first-run.fodt --plan reviewed.toml --output-dir evidence --profile source
odfa11y evidence verify evidence
```

In PowerShell, invoke the last four commands with `& $odfa11y` in place of
`odfa11y`. To retain exact raw bytes on any shell, select a named output with
`--output FILE` for plans or `--sarif FILE` for SARIF.

The preview resolves `META001`. The source run retains the reviewed candidate and
the evidence records. The description and embedded image are protected content.
This example runs without LibreOffice, veraPDF or Java.
