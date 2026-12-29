# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic four-color resources with an independent decoded-pixel oracle."""

import base64
from io import BytesIO
lazy from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from odfa11y.native.process import run_bounded
from odfa11y.odf import NS, OdfDocument, Part, qn
from tests.fixtures.documents import Variant, make_flat

COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)] * 4
PIXELS = bytes(channel for color in COLORS for channel in color)
ALT = "<svg:title>Four-color pattern</svg:title><svg:desc>A synthetic four-color image</svg:desc>"


def png_bytes() -> bytes:
    """Encode the independent color oracle as PNG.

    Returns
    -------
    bytes
        A 4x4 RGB PNG.

    """
    data = BytesIO()
    Image.frombytes("RGB", (4, 4), PIXELS).save(data, format="PNG")
    return data.getvalue()


def writer_resource(
    directory: Path, href: str | None = None, *, navigation: str = "https://example.test/guide"
) -> Path:
    """Create flat Writer input with an embedded image or one declared render dependency.

    Returns
    -------
    Path
        Schema-defined synthetic document; no URI is fetched.

    """
    image = (
        "<draw:image><office:binary-data>"
        + base64.b64encode(png_bytes()).decode()
        + "</office:binary-data></draw:image>"
        if href is None
        else '<draw:image xlink:type="simple" xlink:show="embed" xlink:actuate="onLoad"/>'
    )
    body = (
        '<office:text><text:h text:outline-level="1">Resource controls</text:h>'
        '<text:p><draw:frame draw:name="Asset" text:anchor-type="as-char" '
        'svg:width="2cm" svg:height="2cm">' + image + ALT + "</draw:frame></text:p>"
        '<text:p><text:a xlink:href="https://example.test/guide" xlink:type="simple" '
        'office:name="Read the guide">Read the guide</text:a></text:p></office:text>'
    )
    path = make_flat(directory, "text", Variant(body=body))
    if href is not None or navigation != "https://example.test/guide":
        document = OdfDocument.open(path)
        link = document.tree(Part.CONTENT).find(".//text:a", NS)
        assert link is not None
        link.set(qn("xlink", "href"), navigation)
        node = document.tree(Part.CONTENT).find(".//draw:image", NS)
        assert node is not None
        if href is not None:
            node.set(qn("xlink", "href"), href)
        document.save(path)
    return path


def author_package(flat: Path, soffice: str, destination: Path) -> Path:
    """Have current native Writer save a package from the controlled flat input.

    Returns
    -------
    Path
        The actual native package.

    """
    result = run_bounded(
        [
            soffice,
            f"-env:UserInstallation={(destination.parent / 'author-profile').as_uri()}",
            "--headless",
            "--nologo",
            "--nodefault",
            "--nofirststartwizard",
            "--convert-to",
            "odt",
            "--outdir",
            str(destination),
            str(flat),
        ],
        timeout=120,
    )
    path = destination / f"{flat.stem}.odt"
    assert result.returncode == 0, result
    assert path.is_file(), result
    OdfDocument.open(path)
    return path


def decoded_images(pdf: Path) -> list[tuple[tuple[int, int], bytes]]:
    """Decode emitted images independently of image count or declared dimensions.

    Returns
    -------
    list[tuple[tuple[int, int], bytes]]
        Dimensions and exact RGB pixels of all exported images, including placeholders.

    """
    found = []
    with PdfReader(pdf) as reader:
        for page in reader.pages:
            for item in page.images:
                assert item.data is not None, f"Could not decode exported image {item.name}"
                with Image.open(BytesIO(item.data)) as image:
                    found.append((image.size, image.convert("RGB").tobytes()))
    return found
