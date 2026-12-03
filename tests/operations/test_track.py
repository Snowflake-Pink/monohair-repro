"""The 3D step track: what the browser player reads is what the film renderer reads."""
import json
import zlib

import numpy as np
import pytest

from hair_ops import io, perm_shape as ps
from hair_ops.film import render, scene as sc, track
from hair_ops.model import load_asset
from hair_ops.planner.sample import from_state
from planner_assets import make_dome, plan_of

OPERATIONS = [
    {"id": "outline", "type": "cut_plane", "height_below_nose_mm": 90, "slope": -.1},
    {"id": "layers", "type": "cut_lifted", "elevation_deg": 90, "guide": {"type": "plane", "point_mm": [0, 0, 560], "normal": [0, 0, 1]},
     "selection": {"regions": ["back"]}},
    {"id": "point", "type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [0, -150, 380]}, "selection": {"regions": ["front"]}},
]
DTYPES = {"float32": "<f4", "int16": "<i2", "uint8": "u1", "uint32": "<u4"}


def read(folder):
    """A track's manifest and a function that unpacks one of its arrays."""
    manifest, blob = json.loads((folder / "track.json").read_text(encoding="utf-8")), (folder / "track.bin").read_bytes()

    def array(name):
        entry = manifest["arrays"][name]
        raw = zlib.decompress(blob[entry["offset"]:entry["offset"] + entry["bytes"]])
        return np.frombuffer(raw, DTYPES[entry["dtype"]]).reshape(entry["shape"])
    return manifest, array


def curves(delta, roots, scale):
    return roots[:, None, :] + np.cumsum(delta.astype(np.int16), axis=1, dtype=np.int16) * scale


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    folder = tmp_path_factory.mktemp("track")
    dome = make_dome(folder)
    scene = sc.build(load_asset(dome["config"], dome["root"]), plan_of(dome["asset_id"], *OPERATIONS))
    track.export(scene, folder / "out")
    return scene, *read(folder / "out")


def test_a_track_holds_what_the_renderer_reads(exported):
    scene, manifest, array = exported
    n = scene.sample.count
    assert manifest["format"] == 1 and manifest["strands"] == n and manifest["duration"] == pytest.approx(scene.duration, abs=1e-3)
    assert [s["id"] for s in manifest["steps"]] == [s.operation["id"] for s in scene.steps] and manifest["target"] is None and manifest["masks"] is None
    assert manifest["constants"]["CUT"] == list(sc.CUT) and manifest["constants"]["UNWIND"] == render.UNWIND
    roots = array("root")
    assert np.allclose(roots[:, :3], scene.sample.roots, atol=1e-6) and ((roots[:, 3] >= 0) & (roots[:, 3] < 1)).all()
    back = curves(array("curve"), scene.sample.roots, manifest["curve_scale"])
    assert np.abs(back - scene.curves).max() < manifest["curve_scale"]            # quantised to less than 0.05 mm
    assert manifest["curve_scale"] < 5e-5
    for step, info in zip(scene.steps, manifest["steps"]):
        for name, values in render.step_state(scene, step).items():
            assert np.allclose(array(f"step{step.index}.{name}"), values.astype(np.float32))
        assert np.array_equal(array(f"step{step.index}.tails").astype(bool), step.changed)
        assert len(info["passes"]) == len(step.passes) and info["duration"] == pytest.approx(step.duration, abs=1e-3)
        first, said = step.passes[0], info["passes"][0]
        assert np.allclose(said["finger"], first.finger, atol=1e-5) and len(said["comb_path"]) == 48 and said["cuts"] == first.cuts
    assert np.allclose(array("final_keep"), scene.final_keep) and array("prop.hand").shape[1] == 6
    assert array("bust.f").max() < len(array("bust.v")) and manifest["bust"] == {"texture": None, "uv": False}
    assert [c["title"] for c in manifest["chapters"]][:2] == ["方案总览", "分区"] and len(manifest["camera_keys"][0]) == 7


def test_the_renderer_still_draws_from_the_shared_state(exported):
    scene, _, _ = exported
    still = render.static_state(scene, scene.final_keep)
    assert set(still) == {"a", "b", "c"} and np.allclose(still["b"][:, 0], scene.final_keep) and (still["a"][:, 3] == sc.NEVER).all()
    step = scene.steps[1]
    flags = render.step_state(scene, step)["b"][:, 2].astype(int)
    assert np.array_equal((flags & 2) > 0, step.changed) and np.array_equal((flags & render.MOVING) > 0, step.strand["moving"])
    assert ((flags & render.HELD) > 0).any()                                   # a lifted cut holds its strands


def test_a_restyle_track_carries_the_target_and_the_report_s_silhouettes(tmp_path):
    from hair_ops.restyle import run
    source = make_dome(tmp_path, strands=300, seed=3, asset_id="long")
    target = make_dome(tmp_path, strands=300, seed=5, asset_id="curly")
    state = load_asset(target["config"], tmp_path)
    sample = from_state(state)
    keep = np.minimum(sample.length, .07 + .03 * np.random.default_rng(1).random(sample.count))
    shapes = ps.settle(ps.resample(sample, keep), keep, sample.normals, radius=.007, pitch=.05, start_m=.015, lift_deg=15,
                       clump=ps.clumps(sample.roots, .02))
    points, offsets = io.pack(list(io.native(shapes.reshape(-1, 3), state.shift).reshape(shapes.shape)))
    io.write_hair(tmp_path / "assets/curly/source.hair", points.astype(np.float32), offsets)
    report = run(source["config"], target["config"], tmp_path / "out", root=tmp_path, log=lambda *_: None)
    notes = []
    scene, target_set, masks = track.build_restyle(tmp_path / "out", root=tmp_path, strands=0, log=notes.append)
    track.export(scene, tmp_path / "track", target=target_set, masks=masks)
    manifest, array = read(tmp_path / "track")
    assert not any("differs" in str(note) for note in notes)                    # the masks reproduce the report's IoU
    stages = {s["key"]: s for s in manifest["masks"]["stages"]}
    assert list(stages) == ["before", "cut_only", "result"] and manifest["masks"]["views"] == ["正面", "侧面", "顶面"]
    for key in stages:
        assert stages[key]["iou_mean"] == pytest.approx(report[key]["iou_mean"], abs=2e-3)
        for view in range(3):
            image = array(f"mask.{key}.{view}")
            both, either = (image == 3).sum(), (image > 0).sum()
            assert image.max() <= 3 and both / either == pytest.approx(stages[key]["iou"][view], abs=2e-3)   # the picture is the score
            assert image.shape == array(f"mask.before.{view}").shape              # every stage is cropped alike
    assert manifest["target"]["strands"] == len(array("target.root")) > 100
    shape = curves(array("target.curve"), array("target.root")[:, :3], manifest["target"]["curve_scale"])
    assert np.allclose(shape[:, 0], array("target.root")[:, :3], atol=1e-4)
    beats = [s["beat"] for s in manifest["steps"]]
    assert "perm" in beats and beats[-1] == "trim" and manifest["post_scale"] and array("permed").any()
    perm = manifest["steps"][beats.index("perm")]["perm"]
    assert perm["rods"] and all(len(rod["colour"]) == 3 and rod["t_remove"] > rod["t_wind"] for rod in perm["rods"])
