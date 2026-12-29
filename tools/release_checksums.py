# SPDX-License-Identifier: AGPL-3.0-only
"""Canonical public checksum receipt for a wheel and source archive."""

import re

CHECKSUM_RECEIPT_NAME = "SHA256SUMS"
MAX_CHECKSUM_RECEIPT_BYTES = 4096


def distribution_receipt(digests: dict[str, str]) -> bytes:
    """Format the wheel and source archive digests in their release order."""
    for name in digests:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", name):
            message = "Release distribution names must be safe single-line file names."
            raise ValueError(message)
    return "".join(f"{digest}  {name}\n" for name, digest in digests.items()).encode("ascii")
