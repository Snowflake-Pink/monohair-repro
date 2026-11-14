import numpy as np
import pytest

from hair_ops import io
from hair_ops import perm_shape as ps
from hair_ops.model import load_asset
from hair_ops.plan import validate_plan
from hair_ops.planner.sample import from_state
from hair_ops.target_style import curl_of, helix
from planner_assets import make_dome


def straight(count=4, length=.12, samples=ps.SAMPLES):
    """Strands hanging straight down from roots on a line, with their scalp normals pointing sideways (+x)."""
    s = np.linspace(0, length, samples)
    curves = np.zeros((count, samples, 3))
    curves[:, :, 0] = np.arange(count)[:, None] * .01
    curves[:, :, 2] = -s
    return curves, np.full(count, length), np.tile([1., 0, 0], (count, 1))


def test_rod_and_settled_curl_are_inverse():
    radius, pitch, amount = ps.settled_helix(14, 60, 1200)
    assert 0 < amount < 1 and radius > .007                      # a looser curl than the 7 mm rod radius
    rod, rod_pitch = ps.rod_for(radius, pitch, 1200)
    assert rod == pytest.approx(14) and rod_pitch == pytest.approx(60)


def test_settled_curl_keeps_length_and_shrinks_reach():
    curves, lengths, normals = straight()
    radius, pitch = .006, .03
    out = ps.settle(curves, lengths, normals, radius=radius, pitch=pitch, start_m=.02, lift_deg=0, transition_m=.005)
    arc = np.linalg.norm(np.diff(out, axis=1), axis=2).sum(1)
    assert np.allclose(arc, lengths, rtol=.06)                   # 64 samples per strand
    shrink = pitch / np.hypot(pitch, 2 * np.pi * radius)
    reach = -out[:, -1, 2]
    assert np.allclose(reach, .02 + (lengths - .02) * shrink, atol=.008)
    assert np.allclose(out[:, :5], curves[:, :5], atol=1e-9)     # the protected root length is untouched
    kappa, tau = curl_of(out[0], smooth_mm=1.)
    assert helix(kappa, tau)[0] == pytest.approx(radius, rel=.25)


def test_inactive_strands_stay_and_lift_moves_strands_out():
    curves, lengths, normals = straight()
    still = ps.settle(curves, lengths, normals, radius=.006, pitch=.03, start_m=.02, lift_deg=0, active=np.zeros(4, bool))
    assert np.array_equal(still, curves)
    flat = ps.settle(curves, lengths, normals, radius=.006, pitch=.03, start_m=.02, lift_deg=0)
    lifted = ps.settle(curves, lengths, normals, radius=.006, pitch=.03, start_m=.02, lift_deg=30)
    assert (lifted[:, -1, 0] - flat[:, -1, 0]).min() > .01       # the tips move out along the scalp normal


def test_clumps_group_neighbouring_roots():
    rng = np.random.default_rng(0)
    roots = rng.uniform(-.05, .05, (3000, 3)) * [1, 1, 0]
    clump = ps.clumps(roots, spacing_m=.01)
    for c in np.unique(clump)[:20]:
        members = roots[clump == c]
        assert np.linalg.norm(members - members.mean(0), axis=1).max() < .015


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    """A long wavy dome and, on the same head, a short curly one made from it."""
    root = tmp_path_factory.mktemp("restyle")
    source = make_dome(root, strands=300, seed=3, asset_id="long")
    target = make_dome(root, strands=300, seed=5, asset_id="curly")
    state = load_asset(target["config"], root)
    sample = from_state(state)
    keep = np.minimum(sample.length, .07 + .03 * np.random.default_rng(1).random(sample.count))
    curves = ps.resample(sample, keep)
    curly = ps.settle(curves, keep, sample.normals, radius=.007, pitch=.05, start_m=.015, lift_deg=15, clump=ps.clumps(sample.roots, .02))
    points, offsets = io.pack(list(io.native(curly.reshape(-1, 3), state.shift).reshape(curly.shape)))
    io.write_hair(root / "assets" / "curly" / "source.hair", points.astype(np.float32), offsets)
    return root, source, target


@pytest.fixture(scope="module")
def restyled(pair):
    from hair_ops.restyle import run
    root, source, target = pair
    summary = run(source["config"], target["config"], root / "out", root=root, log=lambda *_: None)
    return root, summary


def test_restyle_plans_cuts_then_perms_and_gets_closer(restyled):
    root, summary = restyled
    plan = validate_plan(io.read_json(root / "out" / "plan.json"))
    kinds = [op["type"] for op in plan["operations"]]
    assert "perm" in kinds and kinds.index("perm") == len(kinds) - kinds[::-1].count("perm")       # perms come last
    from hair_ops.restyle import ROD_SIZES_MM
    assert all(op["rod_diameter_mm"] in ROD_SIZES_MM for op in plan["operations"] if op["type"] == "perm")
    assert summary["result"]["iou_mean"] > summary["before"]["iou_mean"] + .05
    assert summary["result"]["hemline_error_mm"] < summary["before"]["hemline_error_mm"]
    result = load_asset(root / "out" / "result_asset.json", root)
    assert result.count == len(np.load(root / "out" / "result_strand_ids.npy"))


def test_film_shows_the_perm_after_the_cuts(restyled):
    from hair_ops.film import scene as sc
    root, summary = restyled
    plan = io.read_json(root / "out" / "plan.json")
    state = load_asset(summary["source"], root)
    film = sc.build(state, plan)
    perm = film.steps[-1]
    assert perm.kind == "perm" and all(step.kind != "perm" for step in film.steps[:-1])
    assert film.post_curves.shape == (film.sample.count, sc.CURVE, 3) and film.permed is perm.selected
    rods = perm.perm["rods"]
    assert len(rods) == len(perm.passes) and all(r["t_remove"] > perm.perm["rinse"][1] for r in rods)
    from hair_ops.film.perm import rod_position
    rod = rods[0]
    early, parked = rod_position(rod, rod["t_wind"]), rod_position(rod, rod["t_wind"] + rod["wind_time"] + .1)
    assert np.linalg.norm(parked - rod["root"]) < np.linalg.norm(early - rod["root"])             # the rod rolls to the scalp
    assert rod_position(rod, rod["t_remove"] + 1.) is None
    pytest.importorskip("moderngl")
    from hair_ops.film.render import Renderer
    try:
        renderer = Renderer(film, 320, 180, supersample=1, shadow_size=512)
    except Exception as error:                      # no usable OpenGL on this machine
        pytest.skip(f"no offscreen OpenGL: {error}")
    start = film.step_start[-1]
    before = renderer.render(start + .1).astype(int)
    wound = renderer.render(start + perm.perm["process"][0] + 1.).astype(int)
    curled = renderer.render(film.duration - 1.).astype(int)
    assert (np.abs(before - wound).sum(2) > 30).mean() > .005 and (np.abs(wound - curled).sum(2) > 30).mean() > .005
