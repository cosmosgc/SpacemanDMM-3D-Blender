"""Static BYOND color/alpha values, without executing DM expressions."""

import math
import re


WHITE = (1.0, 1.0, 1.0, 1.0)


def color_rgba(value):
    """Decode literal hex colors and rgb(r,g,b[,a]); None means unresolved."""
    if value is None or str(value).strip().lower() == "null":
        return WHITE
    text = str(value).strip().strip('"')
    if re.fullmatch(r"#[0-9a-fA-F]{3,4}|#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}", text):
        digits = text[1:]
        if len(digits) in (3, 4):
            digits = "".join(char * 2 for char in digits)
        channels = [int(digits[i:i + 2], 16) / 255 for i in range(0, len(digits), 2)]
        return tuple(channels if len(channels) == 4 else channels + [1.0])
    match = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*(\d+))?\s*\)", text, re.I)
    if match:
        channels = [int(channel) for channel in match.groups() if channel is not None]
        if all(channel <= 255 for channel in channels):
            return tuple(channel / 255 for channel in (channels if len(channels) == 4 else channels + [255]))
    return None


def appearance_rgba(properties):
    """Return sRGB tint/opacity and unsupported fields for the export report."""
    unresolved = {}
    color = color_rgba(properties.get("color"))
    if color is None:
        unresolved["color"] = str(properties["color"])
        color = WHITE
    try:
        alpha = float(properties.get("alpha", 255))
        if not math.isfinite(alpha):
            raise ValueError
        alpha = min(255, max(0, alpha)) / 255
    except (TypeError, ValueError):
        unresolved["alpha"] = str(properties.get("alpha"))
        alpha = 1.0
    return (*color[:3], color[3] * alpha), unresolved


def linear_rgba(rgba):
    """Blender shader colors and glTF factors are linear, unlike DM hex colors."""
    return (*(channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
              for channel in rgba[:3]), rgba[3])
