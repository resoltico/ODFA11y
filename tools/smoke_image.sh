#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
set -euo pipefail

image=${1:?Specify the locally loaded image}
scratch="$(mktemp -d)"
trap 'rm -rf -- "$scratch"' EXIT
source="$scratch/source"
mkdir "$source"
# docker uses a non-root identity. The source mount remains read-only.
chmod 755 "$scratch" "$source"
cp "$(dirname "$0")/../src/odfa11y/examples/first-run.fodt" "$source/first-run.fodt"
chmod 644 "$source/first-run.fodt"
container=(docker run --rm --platform linux/amd64 --network none --read-only
    --tmpfs /tmp:rw --tmpfs "/work:rw,mode=1777")
audit=("${container[@]}" --volume "$source:/source:ro" "$image")
"${audit[@]}" --json --version > "$scratch/version.json"
json_exit=0
"${audit[@]}" --json audit --schema -- /source/first-run.fodt > "$scratch/audit.json" || json_exit=$?
[[ "$json_exit" -eq 2 ]]
audit_exit=0
"${audit[@]}" audit --schema --strict --sarif - --source-root /source \
    -- /source/first-run.fodt > "$scratch/audit.sarif" || audit_exit=$?
[[ "$audit_exit" -eq 2 ]]
# Verify the real entrypoint and the same read-only mounts as the reusable audit workflow.
python3 - "$scratch" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
version = json.loads((root / "version.json").read_bytes())
assert version["schema_version"] == 1 and version["kind"] == "version"
assert version["cli_contract"] == "odfa11y-cli/4"
assert version["capabilities"]["sarif"] == "sarif-stdout/2"
assert version["capabilities"]["audit"] == "audit-result/3"
audit = json.loads((root / "audit.json").read_bytes())
assert audit["schema_version"] == 3 and audit["kind"] == "result"
assert audit["command"] == "audit" and audit["outcome_kind"] == "errors"
assert audit["payload"]["schema_version"] == 3
assert isinstance(audit["publications"], dict)
report = json.loads((root / "audit.sarif").read_bytes())
assert report["version"] == "2.1.0"
assert [finding["ruleId"] for finding in report["runs"][0]["results"]] == ["META001"]
assert report["runs"][0]["invocations"] == [{"executionSuccessful": True, "exitCode": 2}]
assert report["runs"][0]["artifacts"][0]["location"]["uri"] == "first-run.fodt"
print("Offline OCI entrypoint and raw SARIF gate controls passed.")
PY

# Use a private writable container work area for the multi-command native journey.
"${container[@]}" -i --entrypoint /bin/sh "$image" -es <<'SMOKE'
python -V
soffice --version
verapdf --version
java -version
fc-match LiberationSans
odfa11y example copy first-run.fodt
odfa11y plan create first-run.fodt --output reviewed.toml
sed -i 's/^unanswered = true$/title = "Garden volunteer orientation"/' reviewed.toml
odfa11y plan check first-run.fodt reviewed.toml
odfa11y run first-run.fodt --plan reviewed.toml --output-dir evidence --profile production
odfa11y evidence verify evidence
SMOKE
