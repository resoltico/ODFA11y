# SPDX-License-Identifier: AGPL-3.0-only
"""Parse bounded XML without loading external entities or opening the network."""

from lxml import etree

MAX_DEPTH = 256
MAX_ELEMENTS = 250_000
_FEED_BYTES = 16_384


def parse_secure(data: bytes) -> etree._Element:
    """Parse bytes with structural limits checked as the parser consumes input.

    Large text nodes remain usable for embedded media. The caller owns the input
    byte limit. Structural limits stop further feeds once a bound is crossed.
    """
    parser = etree.XMLPullParser(
        events=("start", "end"),
        resolve_entities=False,
        no_network=True,
        recover=False,
        remove_blank_text=False,
        huge_tree=True,
    )
    source = memoryview(data)
    offset = 0
    while offset < len(source) and source[offset] in b" \t\r\n":
        offset += 1
    depth = elements = 0
    while offset < len(source):
        parser.feed(source[offset : offset + _FEED_BYTES].tobytes())
        offset += _FEED_BYTES
        for event, _element in parser.read_events():
            if event == "start":
                depth += 1
                elements += 1
                if depth > MAX_DEPTH:
                    message = f"XML is nested deeper than {MAX_DEPTH} elements"
                    raise etree.XMLSyntaxError(message, 0, 0, 0)
                if elements > MAX_ELEMENTS:
                    message = f"XML has more than {MAX_ELEMENTS} elements"
                    raise etree.XMLSyntaxError(message, 0, 0, 0)
            else:
                depth -= 1
    return parser.close()
