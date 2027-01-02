# ODFA11y

ODFA11y finds accessibility issues in OpenDocument files and keeps a record of what
was checked. It can apply reviewed edits to a separate copy, check a LibreOffice PDF
export, and package the results for human review.

Source audits cover text, spreadsheets, presentations, drawings, formulas, charts,
images and databases. Native export and validation depend on the format and the tools
installed. See [Accessibility](docs/ACCESSIBILITY.md) for supported combinations.

## Start here

Install the wheel from the [GitHub release](https://github.com/resoltico/ODFA11y/releases/tag/v0.10.0)
using Python 3.15 or newer. With an authenticated GitHub CLI and a POSIX shell:

```sh
gh release download v0.10.0 --repo resoltico/ODFA11y --pattern '*.whl'
gh release verify-asset v0.10.0 odfa11y-0.10.0-py3-none-any.whl --repo resoltico/ODFA11y
python3.15 -m venv .venv
.venv/bin/python -m pip install ./odfa11y-0.10.0-py3-none-any.whl
. .venv/bin/activate
```

[Windows setup and the complete example](docs/WALKTHROUGH.md#installed-wheel-source-only-walkthrough)
are in the walkthrough. To try the installed command in a fresh directory:

```sh
odfa11y example copy first-run.fodt
```

The sample audit reports a missing title and exits 2.

```sh
odfa11y audit first-run.fodt --schema
```

Create the plan:

```sh
odfa11y plan create first-run.fodt --output reviewed.toml
```

Open `reviewed.toml`, find the document metadata question, and replace
`unanswered = true` in that block with
`title = "Garden volunteer orientation"`. Then run:

```sh
odfa11y plan check first-run.fodt reviewed.toml
odfa11y run first-run.fodt --plan reviewed.toml --output-dir evidence --profile source
odfa11y evidence verify evidence
```

Open `evidence/REVIEW.html` in a browser. The source-only run keeps the original
document and writes a candidate plus an evidence bundle. Verification checks the
bundle and reports distribution disposition separately.

The source-only example needs no office application. Native work requires
LibreOffice 26.8 or newer. Independent PDF conformance validation uses
[veraPDF](https://verapdf.org/) and Java. Run `odfa11y doctor` to identify the native
tools. Use [Development](docs/DEVELOPING.md) to work from a checkout.

## Compare responsibilities

| Responsibility | ODFA11y | Native application / independent review |
| --- | --- | --- |
| Inspect ODF source | Read-only semantic, package and optional schema checks across eight families. | Review authored meaning, layout and unsupported structures in the editor. |
| Repair source | Apply supplied decisions to a separate candidate through preservation/schema guards. | Choose truthful descriptions, intended structure and navigation. |
| Export PDF | Invoke supported LibreOffice filters with private captures/profiles. | LibreOffice determines actual font, tagging and layout output. |
| Validate PDF/UA | Inspect observable PDF features and run veraPDF when requested or required. | veraPDF checks machine-verifiable conformance; people assess usability. |
| Compare and retain evidence | Compare text, link destinations and rendered output according to the selected policy. Keep verifiable evidence. | Inspect actual differences, reading order and remaining review items. |

These responsibilities complement one another. A passing source audit, validator or evidence
hash does not establish an accessible publication on its own.

## Choose a task

- [Worked example](docs/WALKTHROUGH.md): a real plan and remaining-finding prediction.
- [Workflow](docs/WORKFLOW.md): audit, review, remediate, export and compare.
- [Plans](docs/PLAN.md): source binding, fingerprints and generated answer reference.
- [Commands and exit statuses](docs/CLI.md): generated options for every CLI command.
- [Application API](docs/API.md): root use cases, typed results, `Tools` and `Profile`.
- [Batch](docs/BATCH.md): independent document runs and aggregate outcomes.
- [Evidence](docs/EVIDENCE.md), [JSON Schemas](docs/SCHEMAS.md) and [SARIF](docs/SARIF.md): consume and verify results.
- [Fidelity](docs/FIDELITY.md): text, URI and rendered-ink comparison policy.
- [Accessibility](docs/ACCESSIBILITY.md) and [native capability probes](docs/CAPABILITIES.md): source, native, PDF and human boundaries.
- [Development](docs/DEVELOPING.md), [architecture](docs/ARCHITECTURE.md) and [releases](docs/RELEASING.md): contribute and qualify artifacts.
- [Rules](docs/RULES.md) and [changelog](CHANGELOG.md).

## License

Created and maintained by Ervins Strauhmanis. Project code uses [AGPL-3.0-only](LICENSE).
See the [project notice](PROJECT-NOTICE.md) for scope and source availability,
[commercial licensing status](LICENSE-COMMERCIAL.md) for the scope of separate terms, and
[contribution terms](.github/CONTRIBUTING.md) before submitting changes.
Bundled unmodified OASIS schemas retain their [OASIS notice](src/odfa11y/odf/schemas/NOTICE.txt);
MathML retains its [W3C notice](src/odfa11y/odf/schemas/mathml/NOTICE.txt), and formula
classifications their [OASIS notice](src/odfa11y/odf/formula_data/NOTICE.txt).
[Schema provenance](src/odfa11y/odf/schemas/PROVENANCE.toml) records sources and digests.
Dependencies and external applications retain their licenses. The Python wheel and source
distribution contain ODFA11y and its bundled resources. The optional [native container
recipe](docs/RELEASING.md#build-the-native-container-locally) also installs LibreOffice and
veraPDF under their respective licenses.
