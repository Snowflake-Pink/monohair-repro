"""An environment where an agent plans a whole restyle one step at a time: cuts, a perm, styling and dry trims.

    python -m hair_ops.agent.restyle_env prepare --asset-config assets/me_big_wavy1/asset.json \\
        --target assets/short_curly1/asset.json --out runs/agent/restyle_prep

`prepare` does the slow work that no decision changes, once: the target re-expressed on this head, every strand's
styled path along the target's flow (and where it leaves the target's hair), the head's distance field. A
RestyleSession loads it in seconds. The agent commits every step itself (add_cut, set_perm, set_styling, add_trim);
the solver (suggest_cut) and the target analysis (suggest_perm) only advise. Quick evaluations use a fixed sample of
strands; finalize evaluates every strand and writes the files hair_ops.restyle writes, so
hair_ops.film.restyle_film can film the agent's plan. Calls, budgets and the trace work as in PlanningSession.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import pickle
import shutil
import sys
import time

from jsonschema import Draft202012Validator
import numpy as np

from .. import io
from .. import perm_shape as ps
from .. import restyle as rs
from .. import styling
from ..model import load_asset
from ..plan import validate_plan
from ..planner.families import FAMILIES
from ..planner.fit import Options, fit_plan
from ..planner.forward import keep_lengths, selection_mask, use_length_maps
from ..planner.sample import from_state, valid_ids
from ..planner.sections import describe
from ..planner.sheet import step_text
from ..target_style import TargetStyle, build as build_target, curl_of

STAGES = {"cut": 0, "perm": 1, "style": 2, "trim": 3}
KIND_NAMES = {"cut": "剪发", "perm": "烫发", "style": "定型", "trim": "干剪修形"}
ZONE_NAMES = [z for z, _ in rs.ZONES]
PLACEMENTS = {"on_base": "压底（发根最蓬）", "half_off_base": "半压底", "off_base": "不压底（发根贴头皮）"}
COORDINATES = "工作坐标：+X 为头的左侧，-Y 为脸朝向，+Z 向上；原点在头模底部中心，单位 mm"
TRIM_CAP_MM = 0.                    # > 0: all dry trims together take at most this much off a strand (0: no cap)
VIEWS = (("正面", 270., 6.), ("侧面", 180., 6.), ("背面", 90., 6.), ("顶面", 250., 72.))
FONT = Path.home() / ".local/share/fonts/DroidSansFallbackFull.ttf"


def prepare(asset_config, target_config, out, *, root=".", log=print):
    out = Path(out)
    if out.exists():
        raise FileExistsError(f"preserving existing output directory: {out}")
    out.mkdir(parents=True)
    began = time.time()
    state = load_asset(asset_config, root)
    style = build_target(state, target_config, root, log=log)
    style.save(out / "target_style.npz")
    target = rs.Target(state, style, target_config, root)
    field = rs.head_field(state)
    full = from_state(state, ids=valid_ids(state))
    log(f"styled paths for {full.count:,} strands ...")
    paths, exit_at, reach = rs.styled_paths(target, full, field)
    np.save(out / "paths.npy", paths.astype(np.float32))
    np.savez(out / "styled.npz", ids=full.ids, exit_at=exit_at, reach=reach, elevation=rs.styled_elevation(paths, full))
    (out / "field.pkl").write_bytes(pickle.dumps(field, protocol=4))
    np.save(out / "clumps.npy", ps.clumps(state.roots))
    io.save_json(out / "prepared.json", {"asset_config": str(asset_config), "target_config": str(target_config),
                                         "root": str(Path(root).resolve()), "strands": int(full.count),
                                         "seconds": round(time.time() - began, 1)})
    log(f"prepared in {time.time() - began:.0f}s")
    return out


@dataclass
class RestyleLimits:
    max_tool_calls: int = 90
    max_cuts: int = 12
    max_trims: int = 3
    max_suggestions: int = 30


TOOLS = {}


def tool(name, description, properties=None, required=()):
    def register(handler):
        TOOLS[name] = ({"name": name, "description": description,
                        "input_schema": {"type": "object", "properties": properties or {}, "required": list(required),
                                         "additionalProperties": False}}, handler)
        return handler
    return register


def _r(x, k=1):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


class RestyleSession:
    def __init__(self, prepared, out_dir, *, request="", limits=None, eval_strands=40000, cut_strands=4000, seed=11,
                 trim_cap_mm=TRIM_CAP_MM, tools=None):
        self.prepared = Path(prepared).resolve()
        meta = io.read_json(self.prepared / "prepared.json")
        self.root, self.asset_config, self.target_config = Path(meta["root"]), meta["asset_config"], meta["target_config"]
        self.out = Path(out_dir).resolve()
        if self.out.exists():
            raise FileExistsError(f"preserving existing output directory: {self.out}")
        (self.out / "trims").mkdir(parents=True)
        self.request, self.limits = request, limits or RestyleLimits()
        self.trim_cap_mm, self.available = float(trim_cap_mm), set(tools or TOOLS)       # trim_cap_mm 0: no cap
        self.renders, self._target_row = 0, None
        absolute = lambda path: str(path if Path(path).is_absolute() else self.root / path)    # the server may run elsewhere
        self.state = load_asset(absolute(self.asset_config), self.root)
        self.style = TargetStyle.load(self.prepared / "target_style.npz")
        self.target = rs.Target(self.state, self.style, absolute(self.target_config), self.root)
        self.field = pickle.loads((self.prepared / "field.pkl").read_bytes())
        self.clump_of = np.load(self.prepared / "clumps.npy")
        self.full = from_state(self.state, ids=valid_ids(self.state))
        with np.load(self.prepared / "styled.npz") as styled:
            if not np.array_equal(styled["ids"], self.full.ids):
                raise ValueError("prepared paths belong to other strands")
            self.exit_at, self.reach, self.elevation = styled["exit_at"], styled["reach"], styled["elevation"]
        self.paths = np.load(self.prepared / "paths.npy", mmap_mode="r")
        self.zones = rs.zone_selections(self.state)
        self.zone_of = np.full(self.full.count, -1)
        for k, zone in enumerate(ZONE_NAMES):
            self.zone_of[selection_mask(self.full, self.zones[zone])] = k
        masks = {zone: self.zone_of == k for k, zone in enumerate(ZONE_NAMES)}
        self.default_rods, self.rod_record = rs.zone_rods(self.style, self.full.ids, masks)
        self.default_placement = {z: rs.placement_for(float(np.median(self.elevation[masks[z]]))) for z in ZONE_NAMES}
        rows = np.sort(np.random.default_rng(seed).choice(self.full.count, min(eval_strands, self.full.count), replace=False))
        self.eval_rows, self.eval = rows, from_state(self.state, ids=self.full.ids[rows])
        self.eval_paths = np.asarray(self.paths[rows], float)
        self.cut_sample = from_state(self.state, max_strands=cut_strands, seed=7)
        self.cut_rows = np.searchsorted(self.full.ids, self.cut_sample.ids)
        self.actions, self.suggestions = [], {}
        self.version, self.evaluated_version, self._unstyled = 0, -1, None
        offsets = self.target.offsets
        pick = np.random.default_rng(0).choice(len(offsets) - 1, min(1500, len(offsets) - 1), replace=False)
        self.target_curvature = float(np.nanmedian([curl_of(self.target.points[offsets[i]:offsets[i + 1]])[0] for i in pick]))
        self.status, self.abort_reason, self.final = "running", None, None
        self.tool_calls, self.model_name, self._sequence, self._began = 0, None, 0, time.perf_counter()
        self.trace("session_start", prepared=str(self.prepared), request=request, limits=asdict(self.limits),
                   eval_strands=int(self.eval.count), total_strands=int(self.full.count), trim_cap_mm=self.trim_cap_mm,
                   tools=sorted(self.available))
        self.checkpoint()

    # ---- bookkeeping (as in PlanningSession) --------------------------------------------------------------
    def trace(self, event, **data):
        self._sequence += 1
        record = {"seq": self._sequence, "time": datetime.now(timezone.utc).isoformat(), "event": event, **data}
        with (self.out / "trace.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False, default=float) + "\n")

    def report(self):
        return {"schema_version": "1.0", "kind": "restyle", "status": self.status, "abort_reason": self.abort_reason,
                "request": self.request, "model": self.model_name, "tool_calls": self.tool_calls, "plan": self.plan_summary(),
                "final": self.final, "elapsed_seconds": time.perf_counter() - self._began, "limits": asdict(self.limits),
                "trim_cap_mm": self.trim_cap_mm, "tools": sorted(self.available)}

    def checkpoint(self):
        io.save_json(self.out / "session.json", self.report())

    def abort(self, reason):
        if self.status == "running":
            self.status, self.abort_reason = "aborted", str(reason)
            self.trace("abort", reason=str(reason))
            self.checkpoint()

    def call(self, name, arguments=None):
        from .session import SessionError
        arguments = {} if arguments is None else arguments
        if self.status != "running":
            raise SessionError(f"session is {self.status}")
        if self.tool_calls >= self.limits.max_tool_calls:
            self.abort(f"工具调用达到上限 {self.limits.max_tool_calls}")
            raise SessionError(self.abort_reason)
        self.tool_calls += 1
        self.trace("tool_call", name=name, arguments=arguments)
        began = time.perf_counter()
        try:
            if name not in TOOLS:
                raise ValueError(f"未知工具 {name}；可用：{', '.join(TOOLS)}")
            spec, handler = TOOLS[name]
            errors = sorted(Draft202012Validator(spec["input_schema"]).iter_errors(arguments), key=lambda e: str(list(e.path)))
            if errors:
                raise ValueError(f"参数 {'/'.join(map(str, errors[0].path)) or '/'}: {errors[0].message}")
            result = {"ok": True, **handler(self, arguments)}
        except (ValueError, KeyError, TypeError, OSError) as exc:
            result = {"ok": False, "error_type": type(exc).__name__, "error": str(exc)}
        self.trace("tool_result", name=name, seconds=time.perf_counter() - began, result=result)
        self.checkpoint()
        return result

    # ---- the plan --------------------------------------------------------------------------------------------
    def parts(self):
        cuts = [a["operation"] for a in self.actions if a["kind"] == "cut"]
        perm = next((a for a in self.actions if a["kind"] == "perm"), None)
        style = next((a for a in self.actions if a["kind"] == "style"), None)
        trims = [a["operation"] for a in self.actions if a["kind"] == "trim"]
        return cuts, (perm["operations"] if perm else None), (style["follow_target_flow"] if style else None), trims

    def plan_summary(self):
        rows = []
        for a in self.actions:
            if a["kind"] == "cut":
                name, how = step_text(a["operation"])
                rows.append({"step": a["operation"]["id"], "kind": "剪发", "what": f"{name} · {describe(a['operation'].get('selection', {}))}：{how}"})
            elif a["kind"] == "perm":
                what = "；".join(f"{dict(rs.ZONES)[op['id'][5:]]} {op['rod_diameter_mm']:.0f} mm 卷杠、螺距 {op['pitch_mm']:.0f} mm、"
                                f"{PLACEMENTS[op['base_placement']]}" for op in a["operations"]) or "不烫"
                rows.append({"step": "perm", "kind": "烫发", "what": what})
            elif a["kind"] == "style":
                rows.append({"step": "style", "kind": "定型", "what": "顺着目标发流吹干定型" if a["follow_target_flow"] else "不定型，自然晾干"})
            else:
                rows.append({"step": a["operation"]["id"], "kind": "干剪修形", "what": a["what"]})
        return rows

    def commit(self, action):
        stage = STAGES[action["kind"]]
        last = max((STAGES[a["kind"]] for a in self.actions), default=0)
        if stage < last:
            raise ValueError(f"步骤顺序是 剪发 → 烫发 → 定型 → 干剪修形；已经到了"
                             f"{KIND_NAMES[[k for k, v in STAGES.items() if v == last][0]]}，不能再{KIND_NAMES[action['kind']]}（可以先 undo）")
        if action["kind"] in ("perm", "style") and any(a["kind"] == action["kind"] for a in self.actions):
            raise ValueError("这一步只能设定一次；要改先 undo")
        self.actions.append(action)
        self.version += 1

    def default_perms(self):
        return [rs.perm_operation(z, self.zones[z], *self.default_rods[z][:2], self.default_placement[z], -1 if z == "left" else 1)
                for z in ZONE_NAMES]

    def shrink(self, rows, perms):
        s = np.ones(len(rows))
        zone = self.zone_of[rows]
        for op in perms:
            s[zone == ZONE_NAMES.index(op["id"][5:])] = rs.curl_shrink(op["rod_diameter_mm"], op["pitch_mm"], op["time_s"])
        return s

    def unstyled_exit(self):
        """Where each strand, hanging as it does now, leaves the target's hair volume."""
        if self._unstyled is None:
            volume = styling.Volume(self.target.points)
            curves = ps.resample(self.full, self.full.length)
            s = self.full.length[:, None] * np.linspace(0, 1, curves.shape[1])[None]
            out = ~volume.inside(curves) & (s > .015)
            both = out[:, :-1] & out[:, 1:]
            first = np.argmax(both, 1)
            self._unstyled = np.where(both.any(1), s[np.arange(len(s)), first], self.full.length)
        return self._unstyled

    def reference(self, rows, *, margin_mm=0., settled=None, short=False):
        """Length each strand should end at: where its (styled, or hanging) path leaves the target's hair, plus what the
        curl takes up. While the plan is open, an undecided perm or styling counts as the suggested rods and styling
        along the target's flow; once a dry trim is in (`settled`), undecided means not done. With `short`, also which
        strands are too short to reach that point."""
        _, perms, styled, trims = self.parts()
        settled = bool(trims) if settled is None else settled
        perms = ([] if settled else self.default_perms()) if perms is None else perms
        styled = (not settled) if styled is None else styled
        exit_at = self.exit_at[rows] if styled else self.unstyled_exit()[rows]
        reach = self.reach[rows] if styled else self.full.length[rows]
        goal, too_short = rs.volume_lengths(exit_at, reach, self.full.length[rows], self.shrink(rows, perms), margin_mm / 1000)
        return (goal, too_short) if short else goal

    def predict(self, sample, rows, paths, *, styled_override=None):
        cuts, perms, styled, trims = self.parts()
        styled = styled if styled_override is None else styled_override
        keep = keep_lengths(sample, cuts)
        axis = styling.resample_paths(paths, np.minimum(keep, self.reach[rows])) if styled else None
        if perms:
            shapes = rs.permed(sample, keep, perms, self.clump_of, self.field, paths=axis)
        else:
            shapes = axis if axis is not None else ps.resample(sample, keep)
        final = keep
        if trims:
            use_length_maps({"operations": trims}, self.out / "trims")
            final = keep_lengths(sample, trims, start=keep)
            shapes = rs.truncate(shapes, keep, final)
        return keep, final, shapes, axis

    # ---- pictures ----------------------------------------------------------------------------------------------
    def _row(self, config, label, strands=20000, size=(380, 430)):
        """One labelled row of views of an asset (on this head)."""
        from PIL import Image, ImageDraw, ImageFont
        from ..film import scene as sc
        from ..film.render import Renderer
        state = load_asset(config, self.root)
        scene = sc.build(state, {"operations": []}, strands=strands)
        renderer = Renderer(scene, *size, supersample=2, shadow_size=1024)
        tiles = []
        try:
            for name, azimuth, elevation in VIEWS:
                renderer.camera = lambda t, a=azimuth, e=elevation: (a, e, scene.center, scene.radius)
                tiles.append(renderer.render(0., keep=scene.sample.length, key=("view", name)))
        finally:
            renderer.ctx.release()
        image = Image.fromarray(np.hstack(tiles))
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(str(FONT), 22) if FONT.exists() else ImageFont.load_default()
        draw.text((12, 10), label, fill=(240, 240, 240), font=font)
        for k, (name, _, _) in enumerate(VIEWS):
            draw.text((k * size[0] + size[0] - 70, 10), name, fill=(200, 200, 200), font=font)
        return np.asarray(image)

    def target_row(self):
        if self._target_row is None:
            from ..target_style import target_strands
            work = self.out / "renders"
            work.mkdir(exist_ok=True)
            config = self.target_config if Path(self.target_config).is_absolute() else self.root / self.target_config
            points, offsets, _ = target_strands(config, self.root, self.style.target_to_source)
            io.write_hair(work / "target.hair", points.astype(np.float32), offsets)
            asset = dict(self.state.config)
            for key, name in (("bust_path", "bust"), ("scalp_path", "scalp"), ("bust_texture_path", "bust_texture")):
                if key in asset:
                    asset[key] = str(Path(self.state.inputs[name]["path"]))
            asset.update({"asset_id": "target_on_this_head", "hair_path": str((work / "target.hair").resolve())})
            io.save_json(work / "target_asset.json", asset)
            self._target_row = self._row(work / "target_asset.json", "目标")
        return self._target_row

    # ---- reporting ---------------------------------------------------------------------------------------------
    def lengths_by_zone(self, keep, rows):
        ref = self.reference(rows)
        error = (keep - ref) * 1000
        zone = self.zone_of[rows]
        out = {}
        for k, name in rs.ZONES:
            m = zone == ZONE_NAMES.index(k)
            if m.any():
                out[k] = {"name": name, "kept_median_mm": _r(np.median(keep[m]) * 1000, 0), "reference_median_mm": _r(np.median(ref[m]) * 1000, 0),
                          "too_long_fraction": _r(np.mean(error[m] > 10), 3), "still_to_remove_mean_mm": _r(np.maximum(error[m], 0).mean()),
                          "too_short_fraction": _r(np.mean(error[m] < -2), 3)}
        return out

    def comparison(self, shapes):
        r = rs.compare(shapes.reshape(-1, 3), self.target)
        return {"iou": {k: round(v, 3) for k, v in r["iou"].items()}, "iou_mean": round(r["iou_mean"], 3),
                "hemline_mm": {k: {"result": v["result"], "target": v["target"], "diff": _r(v["result"] - v["target"])}
                               for k, v in r["hemline_mm"].items()},
                "width_mm": {k: {"result": v["result"], "target": v["target"], "diff": _r(v["result"] - v["target"])}
                             for k, v in r["width_mm"].items()},
                "top_mm": {k: _r(v) for k, v in r["top_mm"].items()},
                "hemline_error_mm": _r(r["hemline_error_mm"]), "width_error_mm": _r(r["width_error_mm"])}

    def cut_effect(self, operation):
        cuts = self.parts()[0]
        before = keep_lengths(self.eval, cuts)
        after = keep_lengths(self.eval, cuts + [operation])
        changed = after < before - 1e-9
        ref = self.reference(self.eval_rows)
        return {"changed_fraction": _r(changed.mean(), 4), "mean_removed_mm": _r((before - after)[changed].mean() * 1000) if changed.any() else 0.,
                "still_to_remove_mean_mm": {"before": _r(np.maximum(before - ref, 0).mean() * 1000), "after": _r(np.maximum(after - ref, 0).mean() * 1000)},
                "too_short_fraction": {"before": _r(np.mean(before < ref - .002), 4), "after": _r(np.mean(after < ref - .002), 4)},
                "by_zone_after": self.lengths_by_zone(after, self.eval_rows),
                "note": "too_short = 比参考长度短 2 mm 以上（剪过头，后面补不回来）；still_to_remove = 还比参考长度长多少（后面还能剪、烫会回缩、干剪会修）"}

    def operation_of(self, args):
        if ("suggestion" in args) == ("operation" in args):
            raise ValueError("给 suggestion（建议编号）或 operation（完整操作）二者之一")
        if "suggestion" in args:
            if args["suggestion"] not in self.suggestions:
                raise ValueError(f"没有建议 {args['suggestion']}；现有：{', '.join(self.suggestions) or '无'}")
            operation = copy.deepcopy(self.suggestions[args["suggestion"]])
        else:
            operation = copy.deepcopy(args["operation"])
        cuts = self.parts()[0]
        operation["id"] = f"c{len(cuts) + 1:02d}"
        if operation.get("type") not in ("cut_plane", "cut_lifted", "cut_length"):
            raise ValueError("剪发操作的 type 只能是 cut_plane、cut_lifted、cut_length")
        if operation.get("type") == "cut_length" and "length_map" in operation:
            raise ValueError("长度图只用于干剪修形（add_trim）")
        validate_plan({"schema_version": "1.0", "asset_id": self.state.config["asset_id"], "units": "mm",
                       "coordinate_system": "blender_z_up_centered_v1", "operations": cuts + [operation]})
        return operation


def rod_table():
    """Settled curl for each stock rod (spiral pitch five times the diameter, 20-minute process): stylist's knowledge."""
    rows = []
    for rod in rs.ROD_SIZES_MM:
        r, p, _ = ps.settled_helix(rod, 5 * rod, rs.TIME_S)
        rows.append({"rod_mm": rod, "pitch_mm": 5 * rod, "settled_curl_radius_mm": _r(r * 1000), "settled_curl_pitch_mm": _r(p * 1000, 0),
                     "length_kept_as_reach": _r(rs.curl_shrink(rod, 5 * rod), 2)})
    return rows


SOURCE = {"suggestion": {"type": "string", "pattern": "^s[0-9]{2}$", "description": "suggest_cut 返回的建议编号"},
          "operation": {"type": "object", "description": "一步完整的剪发操作，字段同 inspect 里的 example_operation，可加 selection"}}
ZONE = {"enum": ZONE_NAMES}


@tool("inspect", "查看现状和目标：各区原长度、目标卷度和发流、按\"定型后走出目标头发体积\"推出的参考长度、现在与目标的三视图对比、可用操作和规则。")
def inspect(session, args):
    s = session
    rows = np.arange(s.full.count)
    ref, short = s.reference(rows, short=True)
    zones = {}
    for k, name in rs.ZONES:
        m = s.zone_of == ZONE_NAMES.index(k)
        z = s.rod_record["zones"][k]
        zones[k] = {"name": name, "strands": int(m.sum()), "length_median_mm": _r(np.median(s.full.length[m]) * 1000, 0),
                    "reference_length_median_mm": _r(np.median(ref[m]) * 1000, 0),
                    "too_short_to_reach_fraction": _r(np.mean(short[m]), 3),
                    "target_curl_radius_mm": _r(z["target_curl_radius_mm"]), "target_curl_pitch_mm": _r(z["target_curl_pitch_mm"], 0),
                    "styled_root_elevation_deg": _r(np.median(s.elevation[m]), 0)}
    before = s.comparison(ps.resample(s.eval, s.eval.length))
    return {"request": s.request or "把现在的发型剪烫成目标发型", "source": s.state.config["asset_id"], "target": s.style.target_id,
            "total_strands": int(s.full.count), "evaluation_strands": int(s.eval.count), "coordinate_system": COORDINATES,
            "nose_height_mm": _r(s.state.nose_z * 1000, 0),
            "zones": zones,
            "reference_note": "参考长度 = 头发顺着目标发流定型后，走出目标头发所占空间的位置，再加上卷会缩掉的长度（烫发和定型还没决定时，按目标卷度推算的卷杠、"
                              "按目标发流定型来算；你的决定提交后按你的决定重算）。原长比参考长度短的头发，剪烫后会比目标短（发量不够）。",
            "now_vs_target": before,
            "operations": {
                "cut": {"tool": "add_cut（可先 suggest_cut / preview_cut）",
                        "techniques": [{"family": f.name, "name": f.label, "what": f.hint, "example_operation": f.example} for f in FAMILIES.values()],
                        "selection": "可加 selection 限定分区：regions（front/back/left/right）、root_height_mm [低, 高]、azimuth_deg [起, 止)，取交集；"
                                     "每步会自动保留至少 20 mm（min_keep_length_mm）"},
                "perm": {"tool": "set_perm" + ("（可先 suggest_perm）" if "suggest_perm" in s.available else "（没有卷杠建议：按目标卷度和下面的对照表自己选）"),
                         "zones": {k: n for k, n in rs.ZONES}, "rod_sizes_mm": list(rs.ROD_SIZES_MM),
                         "pitch_mm": "10–100，螺旋卷的螺距", "placement": PLACEMENTS, "time_s": rs.TIME_S,
                         "rod_table": rod_table(),
                         "note": "卷杠越细卷越紧；卷会让头发回缩，所以剪发时要按回缩多留"},
                "style": {"tool": "set_styling", "what": "是否顺着目标发流吹干定型（不定型则头发按原来的走向垂下）"},
                "trim": {"tool": "add_trim", "what": "干剪修形：把伸出目标头发体积的部分剪掉，可留余量（margin_mm）、限定分区",
                         "cap": (f"干剪只修形：每根发丝所有干剪合计最多剪掉 {s.trim_cap_mm:.0f} mm；超出的长度要在剪发阶段剪掉"
                                 if s.trim_cap_mm > 0 else "不限")},
                **({"render": {"tool": "render", "what": "当前方案的预测结果和目标的多视角渲染图（正面、侧面、背面、顶面）"}}
                   if "render" in s.available else {})},
            "order": "剪发（可多步）→ 烫发（一次）→ 定型（一次）→ 干剪修形（可多步）；undo 撤销最后一步",
            "limits": asdict(s.limits)}


@tool("suggest_cut", "请求解器在当前已提交的剪发基础上建议下一刀（不会提交）。求解器按参考长度加余量拟合；可限定分区、手法。",
      {"margin_mm": {"type": "number", "minimum": 0, "maximum": 80, "description": "比参考长度多留多少，默认 30（留给烫后干剪）"},
       "over_weight": {"type": "number", "minimum": 1, "maximum": 400, "description": "剪过头的代价相对留长的倍数，默认 25；越大越保守"},
       "focus_zone": ZONE, "families": {"type": "array", "items": {"enum": list(FAMILIES)}, "minItems": 1, "uniqueItems": True}})
def suggest_cut(session, args):
    s = session
    if len(s.suggestions) >= s.limits.max_suggestions:
        raise ValueError(f"建议次数达到上限 {s.limits.max_suggestions}")
    cuts = s.parts()[0]
    if len(cuts) >= s.limits.max_cuts:
        raise ValueError(f"剪发已有 {len(cuts)} 步，达到上限")
    goal = s.reference(s.cut_rows)
    options = Options(max_steps=1, margin_mm=args.get("margin_mm", 30.), over_weight=args.get("over_weight", 25.),
                      families=tuple(args.get("families", Options().families)))
    focus = s.zones[args["focus_zone"]] if "focus_zone" in args else None
    proposal = fit_plan(s.cut_sample, goal, options, base_operations=cuts, focus=focus)
    if len(proposal.plan["operations"]) <= len(cuts):
        raise ValueError("求解器没有找到值得追加的一刀（可以减小余量、换分区，或自己写一刀）")
    operation = {k: v for k, v in proposal.plan["operations"][-1].items() if k != "id"}
    sid = f"s{len(s.suggestions) + 1:02d}"
    s.suggestions[sid] = operation
    name, how = step_text({**operation, "id": "x"})
    return {"suggestion": sid, "technique": name, "section": describe(operation.get("selection", {})), "how": how, "operation": operation,
            "effect_if_added": s.cut_effect({**operation, "id": "x"})}


@tool("preview_cut", "预览一刀的效果（不会提交）：剪到多少发丝、平均剪掉多少、和参考长度比还长多少、剪过头多少。",
      SOURCE)
def preview_cut(session, args):
    operation = session.operation_of(args)
    name, how = step_text(operation)
    return {"technique": name, "section": describe(operation.get("selection", {})), "how": how, "effect": session.cut_effect(operation)}


@tool("add_cut", "提交一刀剪发（建议编号或完整操作）。剪发阶段的步骤；烫发、定型或干剪之后不能再加剪发（可以先 undo）。", SOURCE)
def add_cut(session, args):
    s = session
    if len(s.parts()[0]) >= s.limits.max_cuts:
        raise ValueError(f"剪发步数达到上限 {s.limits.max_cuts}")
    operation = s.operation_of(args)
    effect = s.cut_effect(operation)
    s.commit({"kind": "cut", "operation": operation, "source": args.get("suggestion", "own")})
    name, how = step_text(operation)
    return {"step": operation["id"], "technique": name, "section": describe(operation.get("selection", {})), "how": how, "effect": effect}


@tool("suggest_perm", "按目标卷度推算各区卷杠（直径、螺距）和按目标发流离开头皮的角度推算的摆放方式；只是建议，不会提交。")
def suggest_perm(session, args):
    s = session
    out = {}
    for k, name in rs.ZONES:
        z, (stock, pitch, exact) = s.rod_record["zones"][k], s.default_rods[k]
        r, p, amount = ps.settled_helix(stock, pitch, rs.TIME_S)
        out[k] = {"name": name, "target_curl_radius_mm": _r(z["target_curl_radius_mm"]), "target_curl_pitch_mm": _r(z["target_curl_pitch_mm"], 0),
                  "suggested_rod_mm": stock, "exact_rod_mm": _r(exact), "suggested_pitch_mm": pitch,
                  "settled_curl_radius_mm": _r(r * 1000), "settled_curl_pitch_mm": _r(p * 1000, 0), "length_kept_as_reach": _r(rs.curl_shrink(stock, pitch), 2),
                  "styled_root_elevation_deg": _r(np.median(s.elevation[s.zone_of == ZONE_NAMES.index(k)]), 0),
                  "suggested_placement": s.default_placement[k]}
    return {"zones": out, "rod_sizes_mm": list(rs.ROD_SIZES_MM), "placement": PLACEMENTS,
            "note": "卷径 = 定型后卷的半径；length_kept_as_reach = 卷起后还剩多少比例的长度用来往外伸（其余被卷占掉）"}


@tool("set_perm", "提交烫发：各区卷杠直径、螺距、摆放方式；没列出的区不烫，zones 为空表示不烫。只能设定一次（可 undo 后重设）。",
      {"zones": {"type": "array", "maxItems": 5, "items": {"type": "object", "additionalProperties": False,
                                                           "required": ["zone", "rod_diameter_mm", "pitch_mm", "placement"],
                                                           "properties": {"zone": ZONE, "rod_diameter_mm": {"enum": list(rs.ROD_SIZES_MM)},
                                                                          "pitch_mm": {"type": "number", "minimum": 10, "maximum": 100},
                                                                          "placement": {"enum": list(PLACEMENTS)}}}}},
      required=("zones",))
def set_perm(session, args):
    s = session
    seen = [z["zone"] for z in args["zones"]]
    if len(seen) != len(set(seen)):
        raise ValueError("每个区只能出现一次")
    operations = [rs.perm_operation(z["zone"], s.zones[z["zone"]], z["rod_diameter_mm"], z["pitch_mm"], z["placement"],
                                    -1 if z["zone"] == "left" else 1) for z in sorted(args["zones"], key=lambda z: ZONE_NAMES.index(z["zone"]))]
    s.commit({"kind": "perm", "operations": operations})
    zones = {}
    for op in operations:
        r, p, amount = ps.settled_helix(op["rod_diameter_mm"], op["pitch_mm"], op["time_s"])
        zones[op["id"][5:]] = {"settled_curl_radius_mm": _r(r * 1000), "settled_curl_pitch_mm": _r(p * 1000, 0), "setting": _r(amount, 2),
                               "length_kept_as_reach": _r(rs.curl_shrink(op["rod_diameter_mm"], op["pitch_mm"]), 2)}
    return {"step": "perm", "zones": zones, "not_permed": [z for z in ZONE_NAMES if z not in zones]}


@tool("set_styling", "提交定型方式：是否顺着目标发流吹干定型。只能设定一次（可 undo 后重设）。",
      {"follow_target_flow": {"type": "boolean"}}, required=("follow_target_flow",))
def set_styling(session, args):
    session.commit({"kind": "style", "follow_target_flow": bool(args["follow_target_flow"])})
    return {"step": "style", "follow_target_flow": bool(args["follow_target_flow"])}


@tool("add_trim", "提交一次干剪修形：把伸出目标头发体积的部分剪掉（按当前的烫发和定型决定计算），可多留 margin_mm、限定分区。",
      {"margin_mm": {"type": "number", "minimum": 0, "maximum": 60, "description": "比\"走出目标体积处\"多留多少，默认 0"},
       "zones": {"type": "array", "items": ZONE, "minItems": 1, "uniqueItems": True, "description": "只修这些区；默认全部"}})
def add_trim(session, args):
    s = session
    trims = s.parts()[3]
    if len(trims) >= s.limits.max_trims:
        raise ValueError(f"干剪次数达到上限 {s.limits.max_trims}")
    margin = float(args.get("margin_mm", 0.))
    zones = args.get("zones", ZONE_NAMES)
    selected = np.isin(s.zone_of, [ZONE_NAMES.index(z) for z in zones])
    goal = s.reference(np.arange(s.full.count), margin_mm=margin, settled=True)
    capped = np.zeros(s.full.count, bool)
    if s.trim_cap_mm > 0:                                 # all trims together: at most the cap off what the cuts left
        floor = keep_lengths(s.full, s.parts()[0]) - s.trim_cap_mm / 1000
        capped = goal < floor
        goal = np.maximum(goal, floor)
    lengths = np.ones(s.state.count)                      # 1 m: not cut
    lengths[s.full.ids[selected]] = goal[selected]
    name = f"trim_{len(trims) + 1}"
    np.savez_compressed(s.out / "trims" / f"{name}.npz", strand_ids=np.arange(s.state.count), keep_length_m=lengths)
    operation = {"id": name, "type": "cut_length", "length_map": f"{name}.npz", "min_keep_length_mm": 1.}
    use_length_maps({"operations": [operation]}, s.out / "trims")
    cuts = s.parts()[0]
    keep = keep_lengths(s.eval, cuts)
    before = keep_lengths(s.eval, trims, start=keep) if trims else keep
    after = keep_lengths(s.eval, [operation], start=before)
    changed = after < before - 1e-9
    what = "剪到走出目标体积处" + (f"再多留 {margin:.0f} mm" if margin else "") + ("" if len(zones) == len(ZONE_NAMES) else "，只修 " + "、".join(dict(rs.ZONES)[z] for z in zones))
    s.commit({"kind": "trim", "operation": operation, "what": what, "margin_mm": margin, "zones": list(zones)})
    rows = s.eval_rows
    return {"step": name, "what": what, "trimmed_fraction": _r(changed.mean(), 4),
            "mean_removed_mm": _r((before - after)[changed].mean() * 1000) if changed.any() else 0.,
            "limited_by_cap_fraction": _r(np.mean(capped[rows] & selected[rows]), 4),
            "note": f"limited_by_cap：这些发丝要剪的超过了干剪上限 {s.trim_cap_mm:.0f} mm，只剪了上限，剩下的仍然偏长（应在剪发阶段剪掉）"
                    if s.trim_cap_mm > 0 else ""}


@tool("render", "渲染当前方案的预测结果和目标（同一颗头上），正面、侧面、背面、顶面四个角度，上一行是结果，下一行是目标。每次约 20–40 秒。")
def render(session, args):
    from PIL import Image
    s = session
    keep, final, shapes, _ = s.predict(s.eval, s.eval_rows, s.eval_paths)
    s.renders += 1
    work = s.out / "renders" / f"r{s.renders:02d}"
    work.mkdir(parents=True)
    rs.write_result(s.state, s.eval, shapes, work, f"render_{s.renders}")
    picture = np.vstack([s._row(work / "result_asset.json", "预测结果（当前方案）"), s.target_row()])
    path = s.out / "renders" / f"render_{s.renders:02d}.jpg"
    Image.fromarray(picture).save(path, quality=85)
    return {"image": str(path), "plan": s.plan_summary(), "rows": ["预测结果（当前方案）", "目标"], "views": [v[0] for v in VIEWS]}


@tool("undo", "撤销最后提交的一步（剪发、烫发、定型或干剪）。")
def undo(session, args):
    if not session.actions:
        raise ValueError("还没有提交任何步骤")
    action = session.actions.pop()
    session.version += 1
    return {"removed": action["kind"], "plan": session.plan_summary()}


@tool("evaluate", "预测当前方案（已提交的全部步骤）的结果并和目标比较：三视图轮廓 IoU、8 个方位发尾高度和蓬松宽度与目标的差、头顶高度、"
      "各区长度与参考长度对照、卷度。定稿前必须评估。")
def evaluate(session, args):
    s = session
    keep, final, shapes, _ = s.predict(s.eval, s.eval_rows, s.eval_paths)
    out = {"plan": s.plan_summary(), "sample_strands": int(s.eval.count), **s.comparison(shapes),
           "lengths_by_zone": s.lengths_by_zone(final, s.eval_rows)}
    if s.parts()[1]:
        pick = np.flatnonzero(final > .04)[:: max(1, int(np.sum(final > .04)) // 800)]
        values = [curl_of(shapes[i])[0] for i in pick]
        out["curl_curvature_per_m"] = {"result_median": _r(np.nanmedian(values)), "target_median": _r(s.target_curvature)}
    out["notes"] = {"diff": "hemline diff > 0：这个方位的发尾比目标高（偏短）；width diff > 0：比目标宽",
                    "sample": "快速评估只用 4 万根发丝，IoU 比全量评估高约 0.01–0.02；以 finalize 的全量结果为准"}
    s.evaluated_version = s.version
    return out


@tool("finalize", "定稿：在全部发丝上评估当前方案并写出方案文件。必须在最后一次修改之后 evaluate 过。用中文如实总结结果和局限。",
      {"summary": {"type": "string", "minLength": 1, "maxLength": 3000}}, required=("summary",))
def finalize(session, args):
    s = session
    if not s.actions:
        raise ValueError("方案是空的")
    if s.evaluated_version != s.version:
        raise ValueError("最后一次修改之后还没有 evaluate")
    out = s.out / "final"
    out.mkdir()
    cuts, perms, styled, trims = s.parts()
    plan = {"schema_version": "1.0", "asset_id": s.state.config["asset_id"], "units": "mm",
            "coordinate_system": "blender_z_up_centered_v1", "operations": cuts + (perms or []) + trims}
    for op in trims:
        shutil.copy(s.out / "trims" / op["length_map"], out / op["length_map"])
    io.save_json(out / "plan.json", validate_plan(plan))
    use_length_maps(plan, out)
    began = time.time()
    rows = np.arange(s.full.count)
    keep, final, shapes, axis = s.predict(s.full, rows, s.paths)
    result = rs.compare(shapes.reshape(-1, 3), s.target, curls=rs.curl_summary(shapes, final, s.target))
    unstyled = None
    if styled and perms:
        unstyled = rs.compare(s.predict(s.full, rows, s.paths, styled_override=False)[2].reshape(-1, 3), s.target)
    cut_only = rs.compare(ps.resample(s.full, final).reshape(-1, 3), s.target)
    before = rs.compare(ps.resample(s.full, s.full.length).reshape(-1, 3), s.target)
    ceiling = rs.ceiling(s.state, s.target)
    if axis is not None:
        np.savez_compressed(out / "styled_paths.npz", strand_ids=s.full.ids, keep_length_m=keep, paths=np.asarray(axis, np.float32))
    rs.write_result(s.state, s.full, shapes, out, f"{s.state.config['asset_id']}_as_{s.style.target_id}_agent")
    np.save(out / "clumps.npy", s.clump_of)
    shutil.copy(s.prepared / "target_style.npz", out / "target_style.npz")
    _, records = keep_lengths(s.cut_sample, cuts, detail=True)
    zones = {op["id"][5:]: {"name": dict(rs.ZONES)[op["id"][5:]], "rod_mm": op["rod_diameter_mm"], "rod_pitch_mm": op["pitch_mm"],
                            "placement": op["base_placement"]} for op in perms or []}
    report = {"source": s.asset_config, "target": s.target_config, "target_style": s.style.report,
              "planning": {"zones": zones, "cut_fit": {"steps": [{"id": op["id"], "changed_strands": r["changed_strands"],
                                                                  "mean_removed_mm": r["mean_removed_mm"]} for op, r in zip(cuts, records)]},
                           "agent": {"model": s.model_name, "tool_calls": s.tool_calls, "plan": s.plan_summary(), "summary": args["summary"],
                                     "trim_cap_mm": s.trim_cap_mm, "tools": sorted(s.available), "renders": s.renders,
                                     "cut_sources": [a.get("source") for a in s.actions if a["kind"] == "cut"]}},
              "result": result, "without_styling": unstyled, "cut_only": cut_only, "before": before, "ceiling": ceiling,
              "seconds": round(time.time() - began, 1),
              "models": {"cuts": "hair_ops.planner forward model (same as the operators)",
                         "styling": "hair_ops.styling: paths along the target's smoothed flow field", "perm": "hair_ops.perm_shape settled-curl model",
                         "ceiling": "nearest long target strand copied onto every root", "planner": "an agent through hair_ops.agent.restyle_env"}}
    io.save_json(out / "report.json", report)
    s.final = {"iou_mean": round(result["iou_mean"], 3), "iou": {k: round(v, 3) for k, v in result["iou"].items()},
               "hemline_error_mm": round(result["hemline_error_mm"], 1), "width_error_mm": round(result["width_error_mm"], 1),
               "before_iou_mean": round(before["iou_mean"], 3), "ceiling_iou_mean": round(ceiling["iou_mean"], 3), "directory": str(out)}
    s.status = "finalized"
    s.trace("finalize", summary=args["summary"], **s.final)
    return {"status": "finalized", "all_strands": int(s.full.count), **s.final}


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m hair_ops.agent.restyle_env", description="剪烫规划 Agent 的操作环境")
    sub = p.add_subparsers(dest="command", required=True)
    pre = sub.add_parser("prepare", help="一次性准备：目标、定型路径、头部距离场")
    pre.add_argument("--asset-config", required=True)
    pre.add_argument("--target", required=True)
    pre.add_argument("--out", required=True)
    pre.add_argument("--root", default=".")
    sub.add_parser("tools", help="打印工具定义")
    args = p.parse_args(argv)
    if args.command == "tools":
        print(json.dumps([spec for spec, _ in TOOLS.values()], ensure_ascii=False, indent=2))
        return 0
    try:
        prepare(args.asset_config, args.target, args.out, root=args.root)
    except (ValueError, OSError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
