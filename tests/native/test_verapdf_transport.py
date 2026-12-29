# SPDX-License-Identifier: AGPL-3.0-only
"""veraPDF report bytes and diagnostic bytes have independent transport policies."""

import pytest

from odfa11y.errors import ToolFailure
from odfa11y.native import verapdf
from odfa11y.native.process import ToolRun
from odfa11y.native.tools import VeraPdf
from odfa11y.tool_identity import ToolIdentity

TOOL = VeraPdf("verapdf", ToolIdentity("veraPDF", "1.30.4"))


@pytest.mark.parametrize("exit_code", [0, 1])
def test_complete_report_accepts_bounded_diagnostics_without_stderr_eof(
    monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    completed = ToolRun(
        exit_code, b"<report/>", "partial diagnostic", False, True, stderr_eof=False
    )
    monkeypatch.setattr(verapdf, "run_bounded", lambda *_args, **_kwargs: completed)
    result = verapdf.run_verapdf(
        "document.pdf", tool=TOOL, flavour="ua1", timeout=10, max_report_bytes=1024
    )
    assert result == verapdf.ValidationOutput(b"<report/>", "partial diagnostic", exit_code)


@pytest.mark.parametrize(
    ("completed", "message"),
    [
        (
            ToolRun(0, b"<report/>", "native diagnostic", False, False, stdout_eof=False),
            "without a confirmed EOF",
        ),
        (
            ToolRun(1, b"<report/>", "native diagnostic", False, False, stdout_eof=False),
            "without a confirmed EOF",
        ),
        (ToolRun(0, b"<report/>", "native diagnostic", True, False), "exceeded 1024 bytes"),
    ],
)
def test_incomplete_validator_stdout_cannot_supply_a_report(
    monkeypatch: pytest.MonkeyPatch, completed: ToolRun, message: str
) -> None:
    monkeypatch.setattr(verapdf, "run_bounded", lambda *_args, **_kwargs: completed)
    with pytest.raises(ToolFailure, match=message) as refused:
        verapdf.run_verapdf(
            "document.pdf", tool=TOOL, flavour="ua1", timeout=10, max_report_bytes=1024
        )
    assert refused.value.as_record().details == "native diagnostic"
