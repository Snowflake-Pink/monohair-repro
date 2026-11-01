"""Per-original-strand appearance in linear sRGB, independent of geometry."""
from __future__ import annotations

import re
import numpy as np

BASE_HAIR_COLOR = "#b59a7b"


def hex_to_linear(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("hair color must be #RRGGBB")
    srgb = np.array([int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)])
    return np.where(srgb <= .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4).astype("<f4")


def linear_to_srgb(value):
    value = np.clip(np.asarray(value), 0, 1)
    return np.where(value <= .0031308, value * 12.92, 1.055 * value ** (1 / 2.4) - .055)


def initial_colors(config, count):
    return np.tile(hex_to_linear(config.get("base_color_hex", BASE_HAIR_COLOR)), (count, 1))
