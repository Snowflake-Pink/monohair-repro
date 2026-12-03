import numpy as np
import pytest

from hair_ops import io
from hair_ops.compose import Surface, closest_on_triangles, compose, register, signed_distance_grid, sample_grid, transfer, transform
from hair_ops.model import load_asset
from planner_assets import CENTER, make_dome

HEAD_RADIUS = .094                 # the dome's head is 0.09: the new head is a little larger, so hair must be pushed out


def lat_long(center, radii, max_polar_deg=180, rings=24, around=40):
    """A UV sphere (or ellipsoid) in native axes: vertices, triangles, UVs."""
    polar = np.radians(np.linspace(0, max_polar_deg, rings + 1))
    phi = np.linspace(0, 2 * np.pi, around + 1)
    pp, ff = np.meshgrid(polar, phi, indexing="ij")
    direction = np.stack((np.sin(pp) * np.cos(ff), np.cos(pp), np.sin(pp) * np.sin(ff)), -1).reshape(-1, 3)   # Y up
    vertices = center + direction * radii
    uv = np.column_stack((ff.reshape(-1) / (2 * np.pi), 1 - pp.reshape(-1) / np.pi))
    faces = []
    for i in range(rings):
        for j in range(around):
            a, b = i * (around + 1) + j, i * (around + 1) + j + 1
            c, d = a + around + 1, b + around + 1
            faces += [[a, c, b], [b, c, d]]
    return vertices, np.array(faces), uv


def write_head(directory, vertices, faces, uv, scalp_polar=100):
    from PIL import Image
    directory.mkdir(parents=True)
    lines = [f"v {x} {y} {z}\n" for x, y, z in vertices] + [f"vt {a} {b}\n" for a, b in uv]
    lines += [f"f {a + 1}/{a + 1} {b + 1}/{b + 1} {c + 1}/{c + 1}\n" for a, b, c in faces]
    (directory / "head.obj").write_text("".join(lines))
    centre = vertices.mean(0)
    top = np.degrees(np.arccos(np.clip((vertices[faces].mean(1) - centre)[:, 1] / np.linalg.norm(vertices[faces].mean(1) - centre, axis=1), -1, 1)))
    io_lines = [f"v {x} {y} {z}\n" for x, y, z in vertices] + [f"f {a + 1} {b + 1} {c + 1}\n" for a, b, c in faces[top < scalp_polar]]
    (directory / "scalp.obj").write_text("".join(io_lines))
    Image.new("RGB", (32, 32), (200, 160, 140)).save(directory / "head_texture.png")


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    root = tmp_path_factory.mktemp("compose")
    dome = make_dome(root, strands=300)
    native_center = io.native(CENTER[None])[0]
    write_head(root / "head", *lat_long(native_center, HEAD_RADIUS))
    return root, dome


@pytest.fixture(scope="module")
def composed(pair):
    root, dome = pair
    path, report = compose(dome["config"], root / "head", root / "assets" / "me_dome", root=root, registration=np.eye(4),
                           body=True, log=lambda *_: None)
    return root, dome, path, report


def test_closest_points_are_exact():
    rng = np.random.default_rng(1)
    a, b, c = rng.normal(size=(3, 500, 3))
    q = rng.normal(size=(500, 3)) * 2
    got = closest_on_triangles(q, a, b, c)
    u = rng.random((500, 3000, 2))
    u = np.where(u.sum(-1, keepdims=True) > 1, 1 - u, u)
    dense = a[:, None] + (b - a)[:, None] * u[..., :1] + (c - a)[:, None] * u[..., 1:]
    assert np.all(np.linalg.norm(got - q, axis=1) <= np.sqrt(((dense - q[:, None]) ** 2).sum(-1).min(1)) + 1e-12)


def test_registration_recovers_a_known_similarity():
    bust_v, bust_f, _ = lat_long(np.array([0, 1.6, 0]), np.array([.075, .1, .09]))
    angle = np.radians(12)
    truth = np.eye(4)
    truth[:3, :3] = 1.1 * np.array([[np.cos(angle), 0, np.sin(angle)], [0, 1, 0], [-np.sin(angle), 0, np.cos(angle)]])
    truth[:3, 3] = [.2, -1.4, .05]
    head_v = transform(bust_v, truth)                                             # the same head in another frame
    matrix, rmse = register(head_v, bust_f, bust_v, bust_f, head_band=.25, bust_band=.25)
    assert rmse < 1e-3
    assert np.abs(transform(head_v, matrix) - bust_v).max() < 2e-3


def test_signed_distance_is_negative_inside():
    v, f, _ = lat_long(np.zeros(3), .1)
    field = signed_distance_grid(Surface(v, f), step=.004)
    distance = sample_grid(field, np.array([[0, 0, 0], [0, .05, 0], [0, .12, 0], [.125, 0, 0]]))     # the grid reaches 3 cm out
    assert distance[0] == pytest.approx(-.1, abs=.006)                     # facets lie a little inside the true sphere
    assert distance[1] < 0 and distance[2] == pytest.approx(.02, abs=.004) and distance[3] == pytest.approx(.025, abs=.004)
    flipped = signed_distance_grid(Surface(v, f[:, ::-1]), step=.004)       # wound the other way round: same answer
    assert sample_grid(flipped, np.zeros((1, 3)))[0] == pytest.approx(distance[0], abs=1e-9)


def test_roots_sit_on_the_new_scalp_and_hair_stays_outside(composed):
    root, dome, path, report = composed
    assert report["strands"]["kept"] + report["strands"]["dropped_unrooted"] == report["strands"]["source"] == dome["strands"] + 2
    assert report["clearance"]["inside_after"] == 0
    points, offsets = io.read_hair(path.parent / "hair.hair")
    head_v, head_f = io.read_obj(path.parent / "bust.obj")
    native_center = io.native(CENTER[None])[0]
    roots = points[offsets[:-1]]
    assert np.allclose(np.linalg.norm(roots - native_center, axis=1), HEAD_RADIUS, atol=1.2e-3)     # flat facets of the UV sphere
    lengths = np.diff(offsets)
    away = np.concatenate([np.arange(o + 2, o + n) for o, n in zip(offsets[:-1], lengths)])
    assert np.linalg.norm(points[away] - native_center, axis=1).min() > HEAD_RADIUS - 1.5e-3


def test_composed_asset_loads_with_its_photo(composed):
    root, dome, path, _ = composed
    state = load_asset(path, root)
    assert "bust_texture" in state.inputs and state.count == io.read_json(path.parent / "report.json")["strands"]["kept"]
    from hair_ops.head_surface import appearance_arrays
    arrays = appearance_arrays(state)
    assert arrays["bust_uv"].shape == (len(state.bust_f), 3, 2)
    from PIL import Image
    width, height = Image.open(path.parent / "bust_texture.png").size
    assert (width, height) == (32, 32 + 16)


def test_plans_move_to_the_composed_asset(composed):
    root, dome, path, _ = composed
    source, target = load_asset(dome["config"], root), load_asset(path, root)
    strand_map = np.load(path.parent / "composition.npz")["source_strand_ids"]
    plan = {"asset_id": "dome", "operations": [
        {"id": "a", "type": "cut_plane", "height_below_nose_mm": 60, "slope": .2},
        {"id": "b", "type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [0, -50, 400]}, "selection": {"root_height_mm": [300, 400]}},
        {"id": "c", "type": "cut_length", "length_mm": 100, "selection": {"strand_ids": [0, 1, int(strand_map[5]), 301]}}]}
    moved = transfer(plan, source, target, strand_map)
    delta = (source.shift - target.shift) * 1000
    assert moved["asset_id"] == target.config["asset_id"]
    assert moved["operations"][1]["guide"]["point_mm"] == pytest.approx(np.array([0, -50, 400]) + delta)
    assert moved["operations"][1]["selection"]["root_height_mm"] == pytest.approx([300 + delta[2], 400 + delta[2]])
    assert 5 in moved["operations"][2]["selection"]["strand_ids"] and len(moved["operations"][2]["selection"]["strand_ids"]) <= 3
    # the cut plane stays where it was: same height at the same native point
    for state, op in ((source, plan["operations"][0]), (target, moved["operations"][0])):
        y = io.working(np.array([[0, 1.5, .1]]), state.shift)[0, 1]
        z = state.nose_z - op["height_below_nose_mm"] / 1000 + op["slope"] * y
        if state is source:
            first = z + state.shift[2]
        else:
            assert z + state.shift[2] == pytest.approx(first, abs=1e-9)


def test_pipeline_composes_and_moves_the_style(pair, tmp_path):
    root, dome = pair
    from hair_ops.assemble import StageError, run
    plan = tmp_path / "plan.json"
    io.save_json(plan, {"schema_version": "1.0", "asset_id": "dome", "units": "mm", "coordinate_system": "blender_z_up_centered_v1",
                        "operations": [{"id": "a", "type": "cut_length", "length_mm": 120}]})
    config = tmp_path / "pipeline.json"
    io.save_json(config, {"hair": {"asset": str(dome["config"])}, "head": {"dir": str(root / "head")},
                          "compose": {"out": str(tmp_path / "out"), "registration": "estimated", "body": False},
                          "style": {"plan": str(plan)}})
    record = run(config, stages=("hair", "head", "compose", "style"), root=root, log=lambda *_: None)
    assert [record["stages"][s]["status"] for s in ("hair", "head", "compose", "style")] == ["present", "present", "written", "written"]
    assert (tmp_path / "out" / "plan.json").is_file() and (tmp_path / "out" / "pipeline_run.json").is_file()
    again = run(config, stages=("compose", "style"), root=root, log=lambda *_: None)
    assert again["stages"]["compose"]["status"] == "kept"
    assert set(io.read_json(tmp_path / "out" / "pipeline_run.json")["stages"]) == {"hair", "head", "compose", "style"}
    missing = tmp_path / "missing.json"
    io.save_json(missing, {"hair": {"asset": str(dome["config"])}, "head": {"dir": str(tmp_path / "nowhere"), "how": "run the scan"},
                           "compose": {"out": str(tmp_path / "x")}})
    with pytest.raises(StageError, match="run the scan"):
        run(missing, stages=("head",), root=root, log=lambda *_: None)


def test_film_draws_the_photo_on_the_composed_head(composed, tmp_path):
    pytest.importorskip("moderngl")
    from PIL import Image
    from hair_ops.film import scene as sc
    from hair_ops.film.render import Renderer
    root, dome, path, _ = composed
    state = load_asset(path, root)
    film = sc.build(state, {"operations": [{"id": "a", "type": "cut_length", "length_mm": 60}]}, strands=100)
    assert film.bust_uv.shape == (len(state.bust_f), 3, 2) and film.bust_texture == str(state.inputs["bust_texture"]["path"])
    frames = {}
    for colour in ((230, 40, 40), (40, 40, 230)):                  # repaint the photo: only the head's pixels follow
        Image.new("RGB", Image.open(film.bust_texture).size, colour).save(tmp_path / "photo.png")
        film.bust_texture = str(tmp_path / "photo.png")
        try:
            renderer = Renderer(film, 320, 180, supersample=1, shadow_size=512)
        except Exception as error:                                  # no usable OpenGL on this machine
            pytest.skip(f"no offscreen OpenGL: {error}")
        frames[colour] = renderer.render(1., keep=film.sample.length, key="original").astype(int)
    red, blue = frames.values()
    changed = np.abs(red - blue).sum(axis=2) > 60
    assert .01 < changed.mean() < .6
    assert (red[changed, 0] > red[changed, 2]).mean() > .9 and (blue[changed, 2] > blue[changed, 0]).mean() > .9
