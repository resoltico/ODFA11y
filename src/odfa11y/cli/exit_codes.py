# SPDX-License-Identifier: AGPL-3.0-only
"""Map domain outcomes to the standalone command protocol."""

from odfa11y.api import OutcomeKind

_PROCESS_EXIT = {
    OutcomeKind.PASSED: 0,
    OutcomeKind.STRICT_WARNINGS: 1,
    OutcomeKind.ERRORS: 2,
    OutcomeKind.EXECUTION_FAILURE: 3,
    OutcomeKind.USAGE_ERROR: 4,
}


def command_exit(outcome: OutcomeKind) -> int:
    """Map a domain outcome to the standalone command protocol."""
    return _PROCESS_EXIT[outcome]
