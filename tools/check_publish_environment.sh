#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Verify a configured approval gate before a job can target the environment.
set -euo pipefail

repository=${1:?Specify the repository as OWNER/REPO}
environment=${2:?Specify the publishing environment}
if ! gh api "repos/$repository/environments/$environment" |
    jq -e 'any(.protection_rules[]?; .type == "required_reviewers" and (.reviewers | length > 0))' > /dev/null; then
    printf 'Configure required reviewers on the %s environment before publishing.\n' "$environment" >&2
    exit 1
fi
