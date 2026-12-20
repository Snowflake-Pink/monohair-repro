"""Fixed-ID presentation curves, with optional point and strand budgets."""
from __future__ import annotations

from pathlib import Path
import copy

import numpy as np

from . import io
from .appearance import initial_colors, linear_to_srgb
from .head_surface import appearance_arrays


def preview_ids(state, count):
    valid = np.flatnonzero(np.fromiter((len(curve) >= 2 for curve in state.current), dtype=bool))
    return valid if count is None or count >= len(valid) else np.sort(
        np.random.default_rng(7).choice(valid, count, replace=False))


def motion_ids(changed):
    """Keep guide strands available for the tool animation even on a very small selection."""
    return np.asarray(changed, dtype=np.int64)[
        np.linspace(0, len(changed)-1, min(len(changed), 128), dtype=np.int64)].tolist()


def build_source_preview(asset_config, out, *, root, preview_strands=2500, point_limit=None):
    """Export original display curves without executing or validating a plan."""
    from .model import load_asset
    state = load_asset(asset_config, root)
    count = state.count if point_limit is None and state.config.get('preview_strands') == 'all' else preview_strands
    ids = preview_ids(state, count)
    stages = [snapshot(state, ids, 'Original', point_limit=point_limit)]
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    export_preview(out, state, ids, stages, source_only=True, all_strands=count is None or count == state.count)
    return {'id': out.name, 'displayed_strands': len(ids), 'total_strands': state.count}


def build_process_preview(asset_config, plan, out, *, root, preview_strands=2500, point_limit=None):
    """Run the same operators on every strand, or on a fixed subset of original IDs."""
    from .model import load_asset, select
    from .operators import execute
    from .plan import validate_plan
    plan = validate_plan(copy.deepcopy(plan))
    state = load_asset(asset_config, root)
    if state.config['asset_id'] != plan['asset_id']:
        raise ValueError('preview asset and plan differ')
    count = state.count if point_limit is None and state.config.get('preview_strands') == 'all' else preview_strands
    ids = preview_ids(state, count)
    def stages():
        yield snapshot(state, ids, 'Original', point_limit=point_limit)
        for operation in plan['operations']:
            selected = operation
            if count is not None:
                select(state, operation.get('selection', {}))
                selected = copy.deepcopy(operation)
                selection = selected.setdefault('selection', {})
                selection['strand_ids'] = np.intersect1d(ids, selection.get('strand_ids', ids)).tolist()
            report = execute(state, selected, root)
            stage = snapshot(state, ids, operation['id'], point_limit=point_limit)
            stage["affected"] = {key: report[key] for key in ("selected_strands", "changed_strands")}
            if count is None:
                stage["motion_ids"] = motion_ids(report["changed_ids"])
            yield stage
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    export_preview(out, state, ids, stages(), all_strands=count is None or count == state.count)
    io.save_json(out / 'plan.json', plan)
    return {'id': out.name, 'displayed_strands': len(ids), 'total_strands': state.count}


def snapshot(state, ids, label, *, point_limit=None):
    limit = state.config.get('preview_points_per_strand')
    if limit is not None:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 2:
            raise ValueError('preview_points_per_strand must be an integer >= 2')
    if point_limit is not None:
        limit = point_limit if limit is None else min(limit, point_limit)
    curves = [state.current[i] for i in ids]
    rest_curves = [state.rest[i] for i in ids]
    same_pose = all(current is rest for current, rest in zip(curves, rest_curves))

    def pack_display(values):
        if limit is None:
            return io.pack(values)
        sizes = np.fromiter((len(curve) for curve in values), dtype=np.int64, count=len(values))
        steps = np.unique(sizes[sizes > limit])
        indices = {n: np.linspace(0, n - 1, limit, dtype=np.int64) for n in steps}
        return io.pack([q if len(q) <= limit else q[indices[len(q)]] for q in values])

    current, offsets = pack_display(curves)
    working = io.working(current, state.shift).astype("<f4")
    if same_pose:
        resting = working
    else:
        rest, rest_offsets = pack_display(rest_curves)
        assert np.array_equal(offsets, rest_offsets)
        resting = io.working(rest, state.shift).astype("<f4")
    return {"label": label, "current": working, "rest": resting, "offsets": offsets.astype("<u4"),
            "colors_linear": (state.colors_linear if state.colors_linear is not None else initial_colors(state.config, state.count))[ids].copy(),
            "point_limit": limit}


def export_preview(out, state, ids, stages, *, source_only=False, all_strands=False):
    out = Path(out)
    arrays, records = {}, []
    with (out / "preview.bin").open("wb") as stream:
        def add(name, array):
            array = np.ascontiguousarray(array)
            padding = (-stream.tell()) % 16
            stream.write(b"\0" * padding)
            offset = stream.tell(); stream.write(memoryview(array).cast("B") if array.size else b"")
            arrays[name] = {"dtype": array.dtype.str, "shape": list(array.shape), "byte_offset": offset,
                            "byte_length": array.nbytes}
            return name
        add("bust_v", state.bust_v.astype("<f4")); add("bust_f", state.bust_f.astype("<u4"))
        for name, array in appearance_arrays(state).items():
            add(name, array)
        add("strand_ids", ids.astype("<u4")); add("regions", state.labels[ids].astype("i1"))
        add("root_normals", state.root_normals[ids].astype("<f4"))
        point_limit = None
        for i, stage in enumerate(stages):
            if i == 0:
                point_limit = stage.get("point_limit")
            current = add(f"s{i}_current", stage["current"])
            rest = current if stage["current"] is stage["rest"] or np.array_equal(stage["current"], stage["rest"]) else add(f"s{i}_rest", stage["rest"])
            offsets = add(f"s{i}_offsets", stage["offsets"])
            colors = add(f"s{i}_colors", stage["colors_linear"].astype("<f4"))
            records.append({"label": stage["label"], "current": current, "rest": rest, "offsets": offsets, "colors": colors,
                            **{key: stage[key] for key in ("affected", "motion_ids") if key in stage}})
    io.save_json(out / "preview.json", {"schema_version": "1.0", "asset_id": state.config["asset_id"],
                 "geometry": "preview.bin", "arrays": arrays, "stages": records,
                 "displayed_strands": len(ids), "total_strands": state.count,
                 "preview_points_per_strand": point_limit, "all_strands": all_strands,
                 "coordinate_system": "blender_z_up_centered_v1", "units": "m",
                 "nose_z_m": state.nose_z, "region_center_m": state.region_center.tolist(),
                 "source_only": source_only,
                 **({"input_hair_kind": state.config["head_adapter"]["hair_kind"]}
                    if "head_adapter" in state.config else {}),
                 "color_space": "linear_srgb",
                 "interpretation": "rest geometry preview; no gravity, contact or elastic relaxation solved"})


def render_summary(bundle, destination=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Line3DCollection, Poly3DCollection
    bundle = Path(bundle)
    descriptor = io.read_json(bundle / "preview.json")
    raw = (bundle / "preview.bin").read_bytes()
    def array(name):
        spec = descriptor["arrays"][name]
        return np.frombuffer(raw, spec["dtype"], offset=spec["byte_offset"], count=int(np.prod(spec["shape"]))).reshape(spec["shape"])
    stages = descriptor["stages"]
    selected = [0] + list(range(1, len(stages)))
    if len(selected) > 4:
        selected = [0, len(stages)//2, len(stages)-1]
    fig = plt.figure(figsize=(5 * len(selected), 6), facecolor="#11171c")
    bust, faces = array("bust_v"), array("bust_f")
    base = array(stages[0]["current"])
    lo, hi = np.minimum(base.min(0), bust.min(0)), np.maximum(base.max(0), bust.max(0))
    center = (lo + hi) / 2; span = max(hi-lo) * .58
    for col, idx in enumerate(selected):
        ax = fig.add_subplot(1, len(selected), col + 1, projection="3d", facecolor="#11171c")
        q, off = array(stages[idx]["rest"]), array(stages[idx]["offsets"])
        lines = [q[off[i]:off[i+1]] for i in range(len(off)-1)][::max(1, (len(off)-1)//1600)]
        ax.add_collection3d(Poly3DCollection(bust[faces], facecolor="#b1b5b1", edgecolor="none", alpha=.8, zsort="min"))
        colors = linear_to_srgb(array(stages[idx]["colors"]))[::max(1, (len(off)-1)//1600)] if "colors" in stages[idx] else "#c28e58"
        ax.add_collection3d(Line3DCollection(lines, colors=colors, linewidths=.38, alpha=.8))
        ax.set(xlim=(center[0]-span, center[0]+span), ylim=(center[1]-span, center[1]+span), zlim=(center[2]-span, center[2]+span))
        ax.set_box_aspect((1, 1, 1)); ax.view_init(elev=10, azim=-65); ax.set_axis_off()
        ax.set_title(f"{idx:02d}  {stages[idx]['label']}", color="white", fontsize=11, pad=-4)
    fig.suptitle("C OPERATIONS  |  REST GEOMETRY PREVIEW — physical relaxation not solved", color="#b7c8cc", fontsize=12)
    fig.subplots_adjust(left=0, right=1, bottom=0, top=.9, wspace=0)
    path = Path(destination) if destination else bundle / "comparison.png"
    fig.savefig(path, dpi=140, facecolor=fig.get_facecolor()); plt.close(fig)
    return path
