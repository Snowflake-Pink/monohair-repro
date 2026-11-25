"""Render the paper's figures (photo-textured head, no overlays) into docs/paper/fig.

    python docs/paper/render_figs.py [--plain]        # --plain: leave the photo texture off the head

Needs the outputs under runs/ (the pipeline's plan and the agent runs named below) and an OpenGL context; on a CPU node
set __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json (see docs/film/剪发过程成片.md).
Figure 3: one row of four views per result. Figure 1: six moments of the pipeline's plan.
"""
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image

from hair_ops import io
from hair_ops.film import restyle_film as rf
from hair_ops.film import scene as sc
from hair_ops.film.render import Renderer
from hair_ops.model import load_asset
from hair_ops.planner.forward import use_length_maps

ROOT = Path(".").resolve()
FIG = Path(__file__).parent / "fig"
PLAIN = "--plain" in sys.argv
VIEWS = (("front", 270., 6.), ("side", 180., 6.), ("back", 90., 6.), ("top", 250., 72.))
ROWS = {"target": "runs/agent/opus_restyle_judge_nocap_1/session/renders/target_asset.json",     # the target on this head
        "source": "assets/me_big_wavy1/asset.json",
        "pipeline": "runs/restyle/me_to_short_curly1/result_asset.json",
        "opus_cap": "runs/agent/opus_restyle_judge_1/session/final/result_asset.json",
        "opus_nocap": "runs/agent/opus_restyle_judge_nocap_1/session/final/result_asset.json"}
RESTYLE = Path("runs/restyle/me_to_short_curly1")


def asset(config, name, work):
    state = load_asset(config, ROOT)
    if not PLAIN:
        return state
    cfg = {k: v for k, v in state.config.items() if k not in ("bust_texture_path", "composition")}
    cfg.update({"asset_id": name, "hair_path": str(state.inputs["hair"]["path"]), "bust_path": str(state.inputs["bust"]["path"])})
    if "scalp" in state.inputs:
        cfg["scalp_path"] = str(state.inputs["scalp"]["path"])
    io.save_json(work / f"{name}.json", cfg)
    return load_asset(work / f"{name}.json", ROOT)


def main():
    FIG.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="paper_figs_"))
    framing = None
    for name, config in ROWS.items():                       # the target first: the results share its framing
        began = time.time()
        scene = sc.build(asset(config, name, work), {"operations": []}, strands=36000)
        if name == "target":
            framing = (scene.center, scene.radius)
        center, radius = (scene.center, scene.radius) if name == "source" else framing
        renderer = Renderer(scene, 440, 480, supersample=2, shadow_size=1536)
        tiles = []
        for _, azimuth, elevation in VIEWS:
            renderer.camera = lambda t, a=azimuth, e=elevation: (a, e, center, radius)
            tiles.append(renderer.render(0., keep=scene.sample.length, key=("view", azimuth, elevation)))
        renderer.ctx.release()
        Image.fromarray(np.hstack(tiles)).save(FIG / f"r_{name}.jpg", quality=84)
        print(name, round(time.time() - began), "s", flush=True)

    report = io.read_json(RESTYLE / "report.json")
    plan = io.read_json(RESTYLE / "plan.json")
    use_length_maps(plan, RESTYLE)
    state = asset(report["source"], "process", work)
    scene = sc.build(state, plan, strands=40000, script=rf.script_for(plan, state, report, RESTYLE / "styled_paths.npz"))
    kinds = [step.kind for step in scene.steps]
    perm_at, trim_at = scene.step_start[kinds.index("perm")], scene.step_start[-1]
    perm, first = scene.steps[kinds.index("perm")].perm, scene.steps[0]
    moments = {"a": 1.2,                                                                   # the source
               "b": scene.step_start[0] + first.passes[min(2, len(first.passes) - 1)].at(1.6),   # a lifted cut
               "c": perm_at + perm["process"][0] + 1.0,                                    # every rod in
               "d": trim_at + 0.4,                                                         # unwound and styled
               "e": trim_at + sc.STEP_INTRO + 0.6,                                         # the excess, marked
               "f": scene.duration - 1.0}                                                  # the result
    renderer = Renderer(scene, 880, 495, 2)
    for name, t in moments.items():
        image = Image.fromarray(renderer.render(t))
        w, h = image.size
        image.crop((int(w * .26), 0, int(w * .98), h)).save(FIG / f"p_{name}.jpg", quality=86)
        print("moment", name, round(t, 1), flush=True)


if __name__ == "__main__":
    main()
