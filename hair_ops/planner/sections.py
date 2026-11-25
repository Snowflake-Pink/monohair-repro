"""Where on the head an operation applies, in terms `model.select` understands."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .forward import selection_mask

REGION_ZH = {"all": "整头", "front": "前区", "back": "后区", "left": "左区", "right": "右区"}
REGION_SETS = (("all",), ("front",), ("back",), ("left",), ("right",), ("left", "right"),
               ("back", "left", "right"), ("front", "left", "right"))


@dataclass(frozen=True)
class Section:
    regions: tuple = ("all",)
    azimuth_deg: tuple | None = None
    root_height_mm: tuple | None = None

    def selection(self):
        selection = {}
        if self.regions != ("all",):
            selection["regions"] = list(self.regions)
        if self.azimuth_deg is not None:
            selection["azimuth_deg"] = list(self.azimuth_deg)
        if self.root_height_mm is not None:
            selection["root_height_mm"] = list(self.root_height_mm)
        return selection

    def describe(self):
        return describe(self.selection())


def describe(selection):
    """Short Chinese description of a selection, for operation sheets and tool results."""
    regions = selection.get("regions", ["all"])
    narrowed = any(key in selection for key in ("azimuth_deg", "root_height_mm", "strand_ids", "root_brush"))
    parts = [] if regions == ["all"] and narrowed else ["、".join(REGION_ZH[name] for name in regions)]
    if "azimuth_deg" in selection:
        parts.append("方位角 {:.0f}°–{:.0f}°".format(*selection["azimuth_deg"]))
    if "root_height_mm" in selection:
        parts.append("发根高度 {:.0f}–{:.0f} mm".format(*selection["root_height_mm"]))
    if "strand_ids" in selection:
        parts.append(f"指定 {len(selection['strand_ids'])} 根")
    if "root_brush" in selection:
        parts.append("画笔选区")
    return "，".join(parts)


def dictionary(sample, min_strands=12):
    """Standard partings: quadrant groups crossed with root-height halves and thirds."""
    height = sample.root_height * 1000
    lo, hi = np.floor(height.min()) - 1, np.ceil(height.max()) + 1
    half, third, two_thirds = (round(float(q), 1) for q in np.quantile(height, [.5, 1 / 3, 2 / 3]))
    bands = (None, (lo, half), (half, hi), (lo, third), (third, two_thirds), (two_thirds, hi))
    found, seen = [], set()
    for regions in REGION_SETS:
        for band in bands:
            section = Section(regions, None, band)
            mask = selection_mask(sample, section.selection())
            key = mask.tobytes()
            if mask.sum() >= min_strands and key not in seen:
                seen.add(key)
                found.append((section, mask))
    return found


def box(sample, members, avoid=None, height_first=False):
    """Azimuth arc and root-height interval around a set of strands.

    Without `avoid` the box hugs the members. With it, every bound moves out to
    halfway towards the nearest strand to avoid, and is dropped when there is
    none: the widest box that still spares them, so strands the sample did not
    see near the border fall on the right side. The second axis is widened
    inside the already widened first one, so no strand to avoid ends up in a
    corner; `height_first` picks which axis goes first.
    """
    height, azimuth = sample.root_height * 1000, sample.azimuth_deg
    ordered = np.sort(azimuth[members])
    cut = int(np.argmax(np.diff(np.r_[ordered, ordered[0] + 360])))      # the arc starts after the widest empty gap
    first = ordered[(cut + 1) % len(ordered)]
    width = (ordered[cut] - first) % 360
    along = (azimuth - first) % 360                                      # members lie in [0, width]
    lo, hi = height[members].min(), height[members].max()

    def arc_within(low, high):
        beside = along[avoid & (height >= low) & (height <= high) & (along > width)]
        return (-(360 - beside.max()) / 2, width + (beside.min() - width) / 2) if len(beside) else None

    def band_within(before, after):
        inside = avoid & ((along <= after) | (along >= 360 + before))
        below, above = height[inside & (height < lo)], height[inside & (height > hi)]
        if not len(below) and not len(above):
            return None
        return ((lo + below.max()) / 2 if len(below) else np.floor(height.min()) - 1,
                (hi + above.min()) / 2 if len(above) else np.ceil(height.max()) + 1)

    if avoid is None:
        arc, band = (np.floor(first * 10) / 10 - first, np.ceil((first + width) * 10) / 10 + .1 - first), (np.floor(lo * 10) / 10, np.ceil(hi * 10) / 10)
    elif height_first:
        band = band_within(0, width)
        arc = arc_within(*(band or (-np.inf, np.inf)))
    else:
        arc = arc_within(lo, hi)
        band = band_within(*(arc or (-np.inf, np.inf)))
    if arc is not None:
        arc = None if arc[1] - arc[0] >= 359.5 else (round(float(first + arc[0]) % 360, 1), round(float(first + arc[1]) % 360, 1))
    if band is not None:
        band = (round(float(band[0]), 1), round(float(band[1]), 1))
    return Section(("all",), arc, band)
