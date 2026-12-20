"""Atomic, auditable operation bundles and a separate file-based verifier."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import copy
import json
import time

import numpy as np

from . import io
from .appearance import BASE_HAIR_COLOR
from .geometry import arclength, curvature_fields, edge_lengths as get_edge_lengths, interpolate
from .model import load_asset
from .operators import execute
from .plan import validate_plan
from .preview import snapshot, export_preview, preview_ids, motion_ids


def _now():
    return datetime.now(timezone.utc).isoformat()


def apply_plan(asset_config, plan, out_dir, *, root=None, preview_strands=2500, point_limit=None,
               progress=None, preview_ready=None):
    root = Path(root or Path.cwd()).resolve()
    config = Path(asset_config); config = config if config.is_absolute() else root / config
    out = Path(out_dir).resolve()
    if out.exists():
        raise FileExistsError(f"preserving existing output directory: {out}")
    if preview_strands is not None and (isinstance(preview_strands, bool) or
            not isinstance(preview_strands, int) or not 1 <= preview_strands <= 12000):
        raise ValueError("preview_strands must be an integer in [1,12000]")
    plan_dir = Path(plan).resolve().parent if isinstance(plan, (str, Path)) else root
    plan = validate_plan(io.read_json(plan) if isinstance(plan, (str, Path)) else copy.deepcopy(plan))
    state = load_asset(config, root)
    if state.config["asset_id"] != plan["asset_id"]:
        raise ValueError("plan asset_id differs from input asset")
    auxiliaries = {}
    for op in plan["operations"]:
        for key in ("length_map", "calibration_file"):
            if key in op:
                path = (plan_dir / op[key]).resolve()
                auxiliaries[str(path)] = io.digest(path)
    out.mkdir(parents=True, exist_ok=False)
    manifest = {"schema_version": "1.0", "package": "monohair-operations", "status": "building",
                "asset_id": plan["asset_id"], "created_at": _now(), "inputs": state.inputs,
                "auxiliary_inputs": auxiliaries, "model_calls": 0, "api_called": False,
                "parameter_validation": "assumed parameters unless a calibration file says otherwise",
                "physical_simulation": False, "operations": []}
    io.save_json(out / "manifest.json", manifest)
    io.save_json(out / "plan.json", plan)
    began = time.perf_counter()
    try:
        original_lengths = state.lengths()
        ids = preview_ids(state, preview_strands)

        def stages():
            yield snapshot(state, ids, "Original", point_limit=point_limit)
            for index, op in enumerate(plan["operations"]):
                if progress: progress({"stage": op["id"], "progress": index / (len(plan["operations"]) + 2), "message": f"执行操作 {index+1}/{len(plan['operations'])}：{op['type']}"})
                t0 = time.perf_counter()
                report = execute(state, op, plan_dir, progress=(lambda p: progress({"stage": op["id"], "progress": (index + p) / (len(plan["operations"]) + 2), "message": "按原始发丝 ID 处理完整资产"})) if progress else None)
                changed_ids = np.asarray(report.pop("changed_ids"), np.int64)
                keep = state.lengths()
                np.savez_compressed(out / f"step_{index+1:02d}.npz", strand_ids=np.arange(state.count, dtype=np.int64), keep_lengths_m=keep, changed_ids=changed_ids)
                record = {"id": op["id"], "type": op["type"], "elapsed_seconds": time.perf_counter()-t0,
                          "input_pose": op.get("pose", "current"), **report}
                manifest["operations"].append(record)
                io.save_json(out / "manifest.json", manifest)
                stage = snapshot(state, ids, op["id"], point_limit=point_limit)
                stage["affected"] = {key: report[key] for key in ("selected_strands", "changed_strands")}
                if preview_strands is None:
                    stage["motion_ids"] = motion_ids(changed_ids)
                yield stage

        export_preview(out, state, ids, stages(), all_strands=preview_strands is None)
        if preview_ready is not None:
            preview_ready(out)
        if progress: progress({"stage": "export", "progress": .78, "message": "导出完整发丝、静止形状和物理交接文件"})
        current, offsets = io.pack(state.current)
        rest, roff = io.pack(state.rest)
        if not np.array_equal(offsets, roff):
            raise ValueError("current/rest topology differs")
        io.write_hair(out / "current.hair", current, offsets)
        io.write_hair(out / "rest.hair", rest, offsets)
        current_work, rest_work = io.working(current, state.shift), io.working(rest, state.shift)
        edge_lengths, curvature, torsion, torsion_valid, curvature_valid = curvature_fields(rest_work, offsets, return_valid=True)
        current_edge = get_edge_lengths(current_work, offsets)
        max_edge_error = float(np.max(np.abs(edge_lengths-current_edge), initial=0))
        if max_edge_error > 2e-8:
            raise ValueError(f"rest edit changed material edge lengths: {max_edge_error:g} m")
        source_s = np.concatenate(state.material_s)
        keep_lengths = state.lengths()
        io.save_json(out / "material.json", {"schema_version": "1.0", "units": "SI",
                     "strand_colors": "strand_colors.npz", "color_space": "linear_srgb",
                     "radius_m": plan.get("material", {}).get("radius_um", 35) * 1e-6,
                     "young_modulus_pa": plan.get("material", {}).get("young_gpa", 3) * 1e9,
                     "density_kg_m3": plan.get("material", {}).get("density_kg_m3", 1300),
                     "provenance": plan.get("material", {}).get("provenance", "assumed_demo; not inferred from video"),
                     "material_twist": "unmeasured; geometric torsion is not an identified material twist"})
        np.savez_compressed(out / "strand_colors.npz", strand_ids=np.arange(state.count, dtype=np.int64),
                            colors_linear_rgb=state.colors_linear.astype("<f4"))
        manifest["appearance"] = {"schema_version": "1.0", "file": "strand_colors.npz", "color_space": "linear_srgb",
                                  "base_color": state.config.get("base_color_hex", BASE_HAIR_COLOR),
                                  "model": "whole_strand_appearance; not pigment or bleaching chemistry"}
        np.savez_compressed(out / "rod_state.npz", positions_m=current_work.astype("<f4"), rest_positions_m=rest_work.astype("<f4"),
                            offsets=offsets, strand_ids=np.arange(state.count, dtype=np.int64), material_s_m=source_s,
                            rest_edge_lengths_m=edge_lengths.astype("<f4"), rest_curvature_m_inv=curvature.astype("<f4"),
                            rest_geometric_torsion_m_inv=torsion.astype("<f4"), torsion_valid=torsion_valid,
                            curvature_valid=curvature_valid,
                            root_normals=state.root_normals.astype("<f4"), root_distance_to_mesh_vertex_m=state.root_distance.astype("<f4"),
                            region_labels=state.labels, shift_m=state.shift, bust_v=state.bust_v.astype("<f4"), bust_f=state.bust_f.astype("<u4"))
        np.savez_compressed(out / "length_map.npz", strand_ids=np.arange(state.count, dtype=np.int64),
                            original_lengths_m=original_lengths, keep_lengths_m=keep_lengths, region_labels=state.labels)
        for record in state.inputs.values():
            if io.digest(record["path"]) != record["sha256"]:
                raise ValueError("original input changed during execution")
        for path, expected in auxiliaries.items():
            if io.digest(path) != expected:
                raise ValueError("auxiliary input changed during execution")
        manifest.update(status="ready", finished_at=_now(), elapsed_seconds=time.perf_counter()-began,
                        total_strands=state.count, output_points=len(current),
                        changed_length_strands=int(np.count_nonzero(keep_lengths < original_lengths - 1e-8)),
                        max_material_edge_length_error_m=max_edge_error,
                        coordinate_system={"hair_files": "monohair_y_up", "rod_state": "blender_z_up_centered_v1", "units": "m"},
                        region_definition="fixed original root azimuth about scalp bounds; +X right, +Y back in working coordinates",
                        rest_state_assumption="input reconstruction used as observed rest-shape proxy; no inverse material identification",
                        root_mesh_vertex_distance_mm={"median": float(np.median(state.root_distance[state.labels>=0])*1000),
                                                      "p95": float(np.percentile(state.root_distance[state.labels>=0],95)*1000)},
                        files={p.name: {"sha256": io.digest(p), "bytes": p.stat().st_size} for p in sorted(out.iterdir()) if p.name != "manifest.json" and p.is_file()})
        io.save_json(out / "manifest.json", manifest)
        verification = verify_bundle(out, asset_config=config, root=root)
        io.save_json(out / "verification.json", verification)
        if not verification["passed"]:
            raise ValueError("independent bundle validation failed: " + str(verification["checks"]))
        if progress: progress({"stage": "ready", "progress": 1., "message": "完整资产操作及独立校验完成"})
        return manifest
    except BaseException as exc:
        manifest.update(status="failed", error=f"{type(exc).__name__}: {exc}", finished_at=_now())
        io.save_json(out / "manifest.json", manifest)
        raise


def verify_bundle(bundle, *, asset_config=None, root=None):
    """Check serialized results against SOURCE geometry and material coordinates.

    This does not call any cutter or perm editor, nor replay their reports.
    """
    bundle = Path(bundle).resolve()
    manifest = io.read_json(bundle / "manifest.json")
    checks = {}
    checks["ready_manifest"] = manifest.get("status") == "ready" and manifest.get("schema_version") == "1.0"
    if not checks["ready_manifest"]:
        return {"passed": False, "checks": checks}
    checks["output_hashes"] = all(io.inside(bundle, name).is_file() and io.digest(io.inside(bundle, name)) == value["sha256"]
                                  and io.inside(bundle, name).stat().st_size == value["bytes"] for name, value in manifest["files"].items())
    if not checks["output_hashes"]:
        return {"passed": False, "checks": checks}
    root = Path(root or Path.cwd()).resolve()
    cfg_path = Path(asset_config or manifest["inputs"]["asset_config"]["path"])
    if not cfg_path.is_absolute():
        cfg_path = root / cfg_path
    cfg = io.read_json(cfg_path)
    checks["source_asset_declaration"] = cfg.get("asset_id") == manifest["asset_id"] and cfg.get("input_units") == "m" and cfg.get("input_coordinate_system") == "monohair_y_up" and cfg.get("point_order", "root_to_tip") == "root_to_tip"
    for key, cfg_key in (("bust", "bust_path"), ("scalp", "scalp_path"),
                         ("bust_texture", "bust_texture_path")):
        if key in manifest["inputs"]:
            mesh = Path(cfg.get(cfg_key, "")); mesh = mesh if mesh.is_absolute() else root / mesh
            checks["source_" + key + "_hash"] = mesh.is_file() and io.digest(mesh) == manifest["inputs"][key]["sha256"]
    source_path = Path(cfg["hair_path"]); source_path = source_path if source_path.is_absolute() else root/source_path
    checks["source_hair_hash"] = io.digest(source_path) == manifest["inputs"]["hair"]["sha256"]
    original, original_off = io.read_hair(source_path)
    current, offsets = io.read_hair(bundle / "current.hair")
    rest, roff = io.read_hair(bundle / "rest.hair")
    checks["topology"] = np.array_equal(roff, offsets) and len(offsets) == len(original_off)
    if not checks["topology"]:
        return {"passed": False, "checks": checks}
    with np.load(bundle / "rod_state.npz", allow_pickle=False) as data:
        fields = {key: data[key] for key in data.files}
    checks["finite_fields"] = all(np.isfinite(a).all() for a in fields.values() if a.dtype.kind == "f")
    checks["original_ids"] = np.array_equal(fields["strand_ids"], np.arange(len(offsets)-1))
    checks["state_offsets"] = np.array_equal(fields["offsets"], offsets)
    checks["state_field_shapes"] = (fields["root_normals"].shape == (len(offsets)-1,3) and fields["region_labels"].shape == (len(offsets)-1,)
        and fields["shift_m"].shape == (3,) and all(fields[k].shape==(len(current),) for k in
            ("rest_edge_lengths_m", "rest_curvature_m_inv", "rest_geometric_torsion_m_inv", "torsion_valid")))
    source_s = fields["material_s_m"]
    if source_s.shape != (len(current),):
        checks["source_coordinates"] = False
        return {"passed": False, "checks": checks}
    root_error, interpolation_error, max_growth, edge_error, max_s_decrease = 0., 0., 0., 0., 0.
    nonempty_ok = True
    for a, b, c, d in zip(original_off[:-1], original_off[1:], offsets[:-1], offsets[1:]):
        original_q, cq, rq = original[a:b], current[c:d], rest[c:d]
        if bool(len(original_q)) != bool(len(cq)):
            nonempty_ok = False
            continue
        if not len(cq):
            continue
        root_error = max(root_error, float(np.linalg.norm(cq[0].astype(float)-original_q[0])), float(np.linalg.norm(rq[0].astype(float)-original_q[0])))
        s = arclength(original_q); at = source_s[c:d]
        max_s_decrease = max(max_s_decrease, float(np.max(-np.diff(at), initial=0)))
        max_growth = max(max_growth, float(at[-1] - s[-1]), float(-at[0]))
        expected = interpolate(original_q, s, at)
        interpolation_error = max(interpolation_error, float(np.max(np.linalg.norm(cq-expected, axis=1), initial=0)))
        edge_error = max(edge_error, float(np.max(np.abs(np.linalg.norm(np.diff(cq.astype(float), axis=0), axis=1)-np.linalg.norm(np.diff(rq.astype(float), axis=0), axis=1)), initial=0)))
    checks.update(nonempty_curves_preserved=nonempty_ok, roots_preserved=root_error <= 1e-7,
                  current_is_original_material_prefix=interpolation_error <= 2e-6,
                  no_material_growth=max_growth <= 1e-7, monotone_material_coordinates=max_s_decrease <= 1e-10,
                  rest_edge_lengths_preserved=edge_error <= 2e-6)
    shift = fields["shift_m"]
    checks["state_geometry_matches_hair"] = (fields["positions_m"].shape == current.shape and fields["rest_positions_m"].shape == rest.shape
        and np.max(np.abs(fields["positions_m"]-io.working(current, shift)), initial=0) <= 2e-6
        and np.max(np.abs(fields["rest_positions_m"]-io.working(rest, shift)), initial=0) <= 2e-6)
    checks["stored_rest_edge_lengths"] = (fields["rest_edge_lengths_m"].shape == (len(rest),)
        and np.max(np.abs(fields["rest_edge_lengths_m"] - get_edge_lengths(rest, offsets)), initial=0) <= 2e-6)
    with np.load(bundle / "length_map.npz", allow_pickle=False) as lengths:
        measured = np.array([float(arclength(current[a:b])[-1]) if b>a else 0. for a,b in zip(offsets[:-1],offsets[1:])])
        original_measured = np.array([float(arclength(original[a:b])[-1]) if b>a else 0. for a,b in zip(original_off[:-1],original_off[1:])])
        checks["length_map"] = (np.array_equal(lengths["strand_ids"],np.arange(len(offsets)-1))
            and lengths["keep_lengths_m"].shape == measured.shape and lengths["original_lengths_m"].shape == measured.shape
            and np.max(np.abs(lengths["keep_lengths_m"]-measured), initial=0) <= 3e-6
            and np.max(np.abs(lengths["original_lengths_m"]-original_measured), initial=0) <= 1e-8)
    checks["no_model_calls"] = manifest.get("model_calls") == 0 and manifest.get("api_called") is False
    # Old bundles have no appearance field; dye plans must always carry colors.
    plan = io.read_json(bundle / "plan.json")
    if "appearance" in manifest or any(op["type"] == "dye" for op in plan["operations"]):
        appearance = manifest.get("appearance", {})
        checks["appearance_declared"] = (appearance.get("file") == "strand_colors.npz"
                                          and appearance.get("color_space") == "linear_srgb"
                                          and "strand_colors.npz" in manifest["files"])
        if checks["appearance_declared"]:
            with np.load(bundle / "strand_colors.npz", allow_pickle=False) as colors:
                rgb = colors["colors_linear_rgb"]
                checks["appearance_colors"] = (set(colors.files) == {"strand_ids", "colors_linear_rgb"}
                    and np.array_equal(colors["strand_ids"], np.arange(len(offsets)-1))
                    and rgb.shape == (len(offsets)-1, 3) and rgb.dtype.kind == "f"
                    and np.isfinite(rgb).all() and np.all((rgb >= 0) & (rgb <= 1)))
                descriptor = io.read_json(bundle / "preview.json")
                arrays = descriptor["arrays"]; stage = descriptor["stages"][-1]
                if "colors" not in stage:
                    checks["appearance_preview"] = False
                else:
                    raw = (bundle / "preview.bin").read_bytes()
                    def array(name):
                        spec = arrays[name]
                        return np.frombuffer(raw, spec["dtype"], offset=spec["byte_offset"], count=int(np.prod(spec["shape"]))).reshape(spec["shape"])
                    checks["appearance_preview"] = np.array_equal(array(stage["colors"]), rgb[array("strand_ids")])
    checks = {key: bool(value) for key, value in checks.items()}
    return {"schema_version": "1.0", "passed": all(checks.values()), "checks": checks,
            "total_strands": len(offsets)-1, "max_root_displacement_m": root_error,
            "max_source_prefix_error_m": interpolation_error, "max_material_growth_m": max_growth,
            "max_edge_length_error_after_float32_m": edge_error,
            "scope": "file integrity, source geometry, length and attachment invariants; not physical or experimental accuracy"}
