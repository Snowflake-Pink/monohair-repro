"""A small synthetic head of wavy hair for planner tests (deterministic, about 0.1 s to build)."""
import numpy as np

from hair_ops import io

CENTER = np.array([.02, -.03, 1.50])   # working axes before the loader recentres the asset
RADIUS = .09


def _sphere(center, radius, max_polar_deg, rings=10, around=16):
    polar = np.radians(np.linspace(0, max_polar_deg, rings + 1))[1:]
    phi = np.linspace(0, 2 * np.pi, around, endpoint=False)
    vertices = [center + [0, 0, radius]]
    for t in polar:
        vertices += [center + radius * np.array([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)]) for p in phi]
    faces = [[0, 1 + k, 1 + (k + 1) % around] for k in range(around)]
    for r in range(rings - 1):
        a, b = 1 + r * around, 1 + (r + 1) * around
        for k in range(around):
            n = (k + 1) % around
            faces += [[a + k, b + k, b + n], [a + k, b + n, a + n]]
    return np.array(vertices), np.array(faces)


def _obj(path, vertices, faces):
    path.write_text("\n".join(["v " + " ".join(map(repr, map(float, p))) for p in io.native(vertices)]
                              + ["f " + " ".join(str(i + 1) for i in f) for f in faces]) + "\n")


def make_dome(root, strands=360, seed=3, asset_id="dome"):
    rng = np.random.default_rng(seed)
    directory = root / "assets" / asset_id
    directory.mkdir(parents=True)
    # roots on the scalp cap, golden-angle spiral
    k = np.arange(strands)
    polar = np.arccos(1 - (k + .5) / strands * (1 - np.cos(np.radians(95))))
    phi = k * np.pi * (3 - np.sqrt(5))
    normals = np.column_stack((np.sin(polar) * np.cos(phi), np.sin(polar) * np.sin(phi), np.cos(polar)))
    curves, step = [], .005
    for n, length, phase in zip(normals, rng.uniform(.18, .36, strands), rng.uniform(0, 2 * np.pi, strands)):
        outward = np.array([n[0], n[1], 0.]) / max(np.hypot(n[0], n[1]), 1e-9)
        side = np.cross([0, 0, 1.], outward)
        hang = outward * .25 + [0, 0, -1.]
        s = np.arange(int(round(length / step))) * step
        blend = np.minimum(1, s / .04)[:, None]
        direction = (1 - blend) * n + blend * hang + .4 * np.sin(2 * np.pi * s / .06 + phase)[:, None] * side
        direction /= np.linalg.norm(direction, axis=1, keepdims=True)
        curves.append(io.native(np.vstack((CENTER + RADIUS * n, CENTER + RADIUS * n + np.cumsum(direction * step, axis=0)))))
    curves += [io.native(np.array([CENTER + [0, 0, RADIUS]])), np.empty((0, 3))]   # unusable strands keep their IDs
    points, offsets = io.pack(curves)
    io.write_hair(directory / "source.hair", points, offsets)
    scalp_v, scalp_f = _sphere(CENTER, RADIUS, 100)
    head_v, head_f = _sphere(CENTER, RADIUS, 180, rings=14)
    nose, base = len(head_v), len(head_v) + 1
    bust_v = np.vstack((head_v, CENTER + [0, -.105, -.01], CENTER + [0, 0, -.30], CENTER + [.2, 0, -.30]))
    bust_f = np.vstack((head_f, [[1, 2, nose], [len(head_v) - 1, base, base + 1]]))
    _obj(directory / "bust.obj", bust_v, bust_f)
    _obj(directory / "scalp.obj", scalp_v, scalp_f)
    config = {"asset_id": asset_id, "input_units": "m", "input_coordinate_system": "monohair_y_up", "point_order": "root_to_tip",
              "hair_path": f"assets/{asset_id}/source.hair", "bust_path": f"assets/{asset_id}/bust.obj",
              "scalp_path": f"assets/{asset_id}/scalp.obj"}
    io.save_json(directory / "asset.json", config)
    return {"root": root, "config": directory / "asset.json", "asset_id": asset_id, "strands": strands}


def plan_of(asset_id, *operations):
    return {"schema_version": "1.0", "asset_id": asset_id, "units": "mm", "coordinate_system": "blender_z_up_centered_v1",
            "operations": list(operations)}
