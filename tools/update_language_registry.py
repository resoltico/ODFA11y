# SPDX-License-Identifier: AGPL-3.0-only
"""Derive the offline membership index from a separately downloaded IANA registry."""

import argparse
import hashlib
import json
from pathlib import Path


def index(data: bytes) -> dict[str, object]:
    text = data.decode("utf-8")
    entries: dict[str, dict[str, bool]] = {}
    header, *precincts = text.split("%%")
    for record in precincts:
        fields = dict(line.split(": ", 1) for line in record.strip().splitlines() if ": " in line)
        value = fields.get("Subtag") or fields.get("Tag")
        if value is not None:
            entries.setdefault(fields["Type"], {})[value.lower()] = "Deprecated" in fields
    return {
        "source": "https://www.iana.org/assignments/language-subtag-registry/language-subtag-registry",
        "date": header.strip().removeprefix("File-Date: "),
        "sha256": hashlib.sha256(data).hexdigest(),
        "entries": entries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(
        json.dumps(index(args.registry.read_bytes()), sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
