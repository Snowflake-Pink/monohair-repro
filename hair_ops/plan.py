from __future__ import annotations

from importlib.resources import files
import math

from jsonschema import Draft202012Validator

from .io import read_json


def validate_plan(plan):
    schema = read_json(files("hair_ops").joinpath("plan.schema.json"))
    errors = sorted(Draft202012Validator(schema).iter_errors(plan), key=lambda e: str(list(e.path)))
    if errors:
        error = errors[0]
        raise ValueError(f"plan {'/'.join(map(str, error.path)) or '/'}: {error.message}")
    def finite(value):
        if isinstance(value, dict):
            for v in value.values(): finite(v)
        elif isinstance(value, list):
            for v in value: finite(v)
        elif isinstance(value, float) and not math.isfinite(value):
            raise ValueError("plan numbers must be finite")
    finite(plan)
    seen = set()
    for operation in plan["operations"]:
        if operation["id"] in seen:
            raise ValueError("operation IDs must be unique")
        seen.add(operation["id"])
        regions = operation.get("selection", {}).get("regions", ["all"])
        if "all" in regions and len(regions) != 1:
            raise ValueError("selection 'all' cannot be combined with another region")
        guide = operation.get("guide")
        if guide and guide["type"] == "plane" and sum(x*x for x in guide["normal"]) < 1e-16:
            raise ValueError("guide plane normal is zero")
        if guide and guide["type"] == "stationary" and any(key in operation for key in ("elevation_deg", "overdirection_deg")):
            raise ValueError("stationary guide defines the comb direction; do not also specify elevation/overdirection")
        if operation["type"] == "perm":
            zone = operation.get("zone", {"from_tip_mm": 60})
            if "start_fraction" in zone and zone["start_fraction"] >= zone["end_fraction"]:
                raise ValueError("perm fraction interval is reversed or empty")
            if "start_mm" in zone and zone["start_mm"] >= zone["end_mm"]:
                raise ValueError("perm interval is reversed or empty")
            if operation.get("wrap", "planar") == "planar" and operation.get("pitch_mm", 0) != 0:
                raise ValueError("planar winding requires pitch_mm=0")
        if operation["type"] == "thin" and operation["keep_fraction_range"][0] > operation["keep_fraction_range"][1]:
            raise ValueError("thinning keep fraction interval is reversed")
    return plan
