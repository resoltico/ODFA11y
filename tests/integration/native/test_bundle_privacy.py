# SPDX-License-Identifier: AGPL-3.0-only
"""Native integration cases for bundle privacy."""

lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
from lxml import etree

from odfa11y.application.tools import Tools
from odfa11y.status import Profile
from tests.evidence.test_bundle_privacy import assert_path_free, run, workspace
from tests.fixtures.runs import RunSettings


@pytest.mark.usefixtures("required_verapdf")
def test_raw_tool_reports_of_a_real_run_are_not_leaked(
    tmp_path: Path, external_tool: Callable[..., str]
) -> None:
    directory = workspace(tmp_path)
    options = RunSettings(
        tools=Tools(
            soffice=external_tool("soffice", "libreoffice"), verapdf=external_tool("verapdf")
        ),
        profile=Profile.parse("production"),
    )
    bundle = run(directory, options)
    assert_path_free(bundle, tmp_path)
    root = etree.parse(bundle / "verapdf.xml").getroot()
    assert root.findtext("./jobs/job/item/name") == "remediated.pdf"
