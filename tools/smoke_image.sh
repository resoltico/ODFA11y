#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
set -euo pipefail

image=${1:?Specify the locally loaded image}
docker run --rm -i --platform linux/amd64 --network none --read-only \
    --tmpfs /tmp:rw --tmpfs /work:rw,mode=1777 --entrypoint /bin/sh "$image" -es <<'SMOKE'
python -V
soffice --version
verapdf --version
java -version
fc-match LiberationSans
python -c 'from importlib.resources import files; from pathlib import Path; Path("first-run.fodt").write_bytes(files("odfa11y").joinpath("examples", "first-run.fodt").read_bytes())'
odfa11y plan create first-run.fodt --output reviewed.toml
sed -i 's/^unanswered = true$/title = "Garden volunteer orientation"/' reviewed.toml
odfa11y plan check first-run.fodt reviewed.toml
odfa11y run first-run.fodt --plan reviewed.toml --output-dir evidence --profile production
odfa11y verify-evidence evidence
SMOKE
