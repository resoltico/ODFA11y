#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
set -euo pipefail

image=${1:?Specify the image reference}
archive=${2:?Specify an output OCI archive}
if [[ -e "$archive" || -L "$archive" ]]; then
    echo 'Choose an unoccupied OCI archive path.' >&2
    exit 1
fi

docker buildx build --platform linux/amd64 --tag "$image" \
    --provenance=mode=max \
    --sbom=generator=docker.io/docker/buildkit-syft-scanner@sha256:a190379321cf51fba8c284a1834555b55e7bf58d577d574db23370461defc430 \
    --output "type=oci,dest=$archive" .
