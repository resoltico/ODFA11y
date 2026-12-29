# SPDX-License-Identifier: AGPL-3.0-only
"""WCAG 2.2 contrast observations for established solid sRGB pairs."""

from dataclasses import dataclass, field
from typing import Literal

CONTRAST_PRODUCER = "text-contrast"
SRGB_LINEAR_THRESHOLD = 0.04045

type RGB = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class MeasuredContrast:
    location: str
    ratio: float
    minimum: float
    result: Literal["meets", "below"]
    state: Literal["measured"] = field(default="measured", init=False)


@dataclass(frozen=True, slots=True)
class UnmeasuredContrast:
    location: str
    reason: str
    state: Literal["unmeasured"] = field(default="unmeasured", init=False)


type Contrast = MeasuredContrast | UnmeasuredContrast


@dataclass(frozen=True, slots=True)
class ContrastMeasurements:
    producer: Literal["text-contrast"] = field(default=CONTRAST_PRODUCER, init=False)
    contrast: tuple[Contrast, ...] = ()

    @property
    def below(self) -> int:
        return sum(
            isinstance(row, MeasuredContrast) and row.result == "below" for row in self.contrast
        )


def _linear(channel: float) -> float:
    return (
        channel / 12.92 if channel <= SRGB_LINEAR_THRESHOLD else ((channel + 0.055) / 1.055) ** 2.4
    )


def _luminance(colour: RGB) -> float:
    red, green, blue = map(_linear, colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def measure(
    location: str, foreground: RGB, background: RGB, points: float, *, bold: bool
) -> MeasuredContrast:
    low, high = sorted((_luminance(foreground), _luminance(background)))
    ratio = (high + 0.05) / (low + 0.05)
    minimum = 3.0 if points >= (14 if bold else 18) else 4.5
    return MeasuredContrast(location, ratio, minimum, "meets" if ratio >= minimum else "below")
