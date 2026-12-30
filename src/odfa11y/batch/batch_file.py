# SPDX-License-Identifier: AGPL-3.0-only
"""Parse explicit batch inputs and reject ambiguous destinations before execution."""

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from odfa11y.errors import InvalidOption, OutputOccupied, PlanError, Remedy, RemedyAction
from odfa11y.publish import require_usable_destination
from odfa11y.status import WarningPolicy
from odfa11y.tool_timeout import Timeout

MAX_BATCH_BYTES = 1024 * 1024
MAX_BATCH_ITEMS = 256
BATCH_SCHEMA_VERSION = 2
BATCH_CONTRACT = "serial-journal-1"

ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
RESERVED_IDS = frozenset({
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


@dataclass(frozen=True, slots=True)
class ItemOptions:
    warning_policy: WarningPolicy | None = None
    timeout: float | None = None


def _options(value: object) -> ItemOptions:
    if not isinstance(value, dict) or set(value) - {"warning_policy", "timeout"}:
        message = "Only warning_policy and timeout may be overridden per batch item."
        raise PlanError(message)
    try:
        warning_policy = (
            WarningPolicy(value["warning_policy"]) if "warning_policy" in value else None
        )
        timeout = float(Timeout(value["timeout"])) if "timeout" in value else None
    except (ValueError, InvalidOption) as error:
        message = "A batch item has an invalid warning policy or timeout."
        raise PlanError(message) from error
    return ItemOptions(warning_policy, timeout)


@dataclass(frozen=True, slots=True)
class BatchItem:
    """One named source and explicitly selected configuration."""

    id: str
    source: Path
    plan: Path
    options: ItemOptions = field(default_factory=ItemOptions)


def load_batch_file(batch_file: Path, *, base: Path | None = None) -> tuple[BatchItem, ...]:
    """Load a strict batch file with portable, case-insensitively unique IDs.

    Returns
    -------
    tuple[BatchItem, ...]
        Inputs in batch file order, resolved relative to its directory.

    Raises
    ------
    PlanError
        The batch file or an entry is invalid.

    """
    try:
        with batch_file.open("rb") as stream:
            encoded = stream.read(MAX_BATCH_BYTES + 1)
        if len(encoded) > MAX_BATCH_BYTES:
            message = "Batch manifest exceeds the 1 MiB limit."
            raise PlanError(message)
        data = tomllib.loads(encoded.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeError) as exc:
        msg = "Invalid batch TOML batch file"
        raise PlanError(msg) from exc
    entries = data.get("documents")
    version = data.get("schema_version")
    if (
        type(version) is not int
        or version != BATCH_SCHEMA_VERSION
        or data.get("contract") != BATCH_CONTRACT
    ):
        msg = "Unsupported batch manifest. Create a version 2 serial-journal-1 manifest."
        raise PlanError(msg)
    if (
        set(data) != {"documents", "schema_version", "contract"}
        or not isinstance(entries, list)
        or not 1 <= len(entries) <= MAX_BATCH_ITEMS
    ):
        msg = "Batch manifest requires between 1 and 256 document entries."
        raise PlanError(msg)
    base = batch_file.parent if base is None else base
    items = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {"options"} != {"id", "source", "plan"}:
            msg = "Each batch document requires id, source and plan, with optional options."
            raise PlanError(msg)
        identity = entry["id"]
        if (
            not isinstance(identity, str)
            or not ID_PATTERN.fullmatch(identity)
            or identity.upper() in RESERVED_IDS
        ):
            msg = "Batch IDs require 1-64 ASCII letters, digits, underscores or hyphens"
            raise PlanError(msg)
        if identity.casefold() in seen:
            msg = "Batch IDs must be unique ignoring case"
            raise PlanError(msg)
        seen.add(identity.casefold())
        items.append(
            BatchItem(
                identity,
                _input(base, entry["source"]),
                _input(base, entry["plan"]),
                _options(entry.get("options", {})),
            )
        )
    return tuple(items)


def _input(base: Path, value: object) -> Path:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        msg = "Batch source and plan must be nonempty relative paths"
        raise PlanError(msg)
    path = Path(value)
    if path.is_absolute() or re.match(r"^[A-Za-z]:", value) or value.startswith(("/", "\\")):
        msg = "Batch source and plan paths must be relative to the batch file"
        raise PlanError(msg)
    return base / path


def preflight(
    batch_file: Path, output: Path, items: tuple[BatchItem, ...], *, resume: bool = False
) -> None:
    """Reject occupied, aliased or overlapping output paths before any writes.

    Raises
    ------
    OutputOccupied
        The new batch root would touch existing or input data.

    """
    require_usable_destination(output)
    fresh_root = Remedy(RemedyAction.CHOOSE_BATCH_ROOT, output.name)
    absolute = output.absolute()
    if any(path.is_symlink() for path in (absolute, *absolute.parents)):
        msg = "Batch output and its ancestors must not be symbolic links"
        raise OutputOccupied(msg, remedy=fresh_root)
    if not resume and absolute.exists():
        msg = "Batch output directory must not exist"
        raise OutputOccupied(msg, remedy=fresh_root)
    root = absolute.resolve()
    for path in (batch_file, *(item.source for item in items), *(item.plan for item in items)):
        if path.absolute().is_relative_to(absolute) or path.resolve().is_relative_to(root):
            msg = "Batch output must not contain a batch file, source or plan"
            raise OutputOccupied(msg, remedy=fresh_root)
