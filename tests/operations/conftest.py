from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from hair_ops import io


@pytest.fixture
def asset(tmp_path):
    directory = tmp_path / "assets/tiny"; directory.mkdir(parents=True)
    roots = np.array([[.08,0,.30], [0,.08,.30], [-.08,0,.30], [0,-.08,.30],
                      [.06,.06,.30], [-.06,.06,.30], [-.06,-.06,.30], [.06,-.06,.30]])
    curves = [io.native(r + np.column_stack((np.zeros(81), np.zeros(81), -np.linspace(0,.4,81)))) for r in roots]
    curves += [io.native(np.array([[0,0,.4],[0,0,.395]])), io.native(np.array([[0,0,.4]])), np.empty((0,3))]
    points, offsets = io.pack(curves)
    io.write_hair(directory / "source.hair", points, offsets)
    vertices = np.array([[.11,0,.3], [0,.11,.3], [-.11,0,.3], [0,-.11,.3], [0,0,.41], [0,0,.19], [0,0,0], [0,-.15,.25]])
    faces = np.array([[0,1,4],[1,2,4],[2,3,4],[3,0,4],[1,0,5],[2,1,5],[3,2,5],[0,3,5],[0,6,7]])
    def obj(path, v, f):
        path.write_text("\n".join(["v " + " ".join(map(str,p)) for p in io.native(v)] + ["f " + " ".join(str(x+1) for x in t) for t in f]) + "\n")
    obj(directory / "bust.obj",vertices,faces)
    obj(directory / "scalp.obj",vertices[:6],faces[:8])
    config = {"asset_id":"tiny", "input_units":"m", "input_coordinate_system":"monohair_y_up", "point_order":"root_to_tip",
              "hair_path":"assets/tiny/source.hair", "bust_path":"assets/tiny/bust.obj", "scalp_path":"assets/tiny/scalp.obj"}
    io.save_json(directory / "asset.json",config)
    return {"root":tmp_path, "config":directory / "asset.json", "directory":directory, "curves":curves}


def make_plan(*operations):
    return {"schema_version":"1.0", "asset_id":"tiny", "units":"mm", "coordinate_system":"blender_z_up_centered_v1", "operations":list(operations)}
