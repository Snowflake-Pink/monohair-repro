import numpy as np
import pytest

from hair_ops.film import scene as sc
from hair_ops.model import load_asset
from hair_ops.planner.forward import keep_lengths
from planner_assets import make_dome, plan_of

OPERATIONS = [
    {"id": "outline", "type": "cut_plane", "height_below_nose_mm": 90, "slope": -.1},
    {"id": "layers", "type": "cut_lifted", "elevation_deg": 90, "guide": {"type": "plane", "point_mm": [0, 0, 560], "normal": [0, 0, 1]},
     "selection": {"regions": ["back"]}},
    {"id": "colour", "type": "dye", "color": [.4, .2, .1]},
    {"id": "nothing", "type": "cut_length", "length_mm": 900},
    {"id": "crown", "type": "cut_length", "length_mm": 120, "selection": {"root_height_mm": [380, 500]}},
    {"id": "point", "type": "cut_lifted", "guide": {"type": "stationary", "point_mm": [0, -150, 380]}, "selection": {"regions": ["front"]}},
    {"id": "texture", "type": "thin", "probability": .5, "keep_fraction_range": [.85, .97]},
]
SHOWN = ["outline", "layers", "crown", "point", "texture"]
SCRIPT = {"title": "测试", "steps": {"outline": {"title": "外轮廓", "phase": "定外轮廓", "purpose": "定长度", "detail": 2, "chunk_deg": 180}}}


@pytest.fixture(scope="module")
def dome(tmp_path_factory):
    return make_dome(tmp_path_factory.mktemp("film"))


@pytest.fixture(scope="module")
def film(dome):
    return sc.build(load_asset(dome["config"], dome["root"]), plan_of(dome["asset_id"], *OPERATIONS), script=SCRIPT)


def test_steps_are_the_cuts_that_change_something(film):
    assert [step.operation["id"] for step in film.steps] == SHOWN
    assert film.skipped == ["colour", "nothing"]
    assert [step.kind for step in film.steps] == ["fall", "held", "held", "held", "point"]
    first = film.steps[0]
    assert (first.title, first.phase, first.purpose, first.detail_passes) == ("外轮廓", "定外轮廓", "定长度", 2)
    assert film.steps[1].title == film.steps[1].name                 # no script entry: the operation sheet's wording


def test_the_film_ends_at_the_lengths_the_plan_gives(film):
    cuts = [operation for operation in OPERATIONS if operation["id"] in SHOWN]
    np.testing.assert_allclose(film.final_keep, keep_lengths(film.sample, cuts), atol=1e-12)
    for earlier, later in zip(film.steps, film.steps[1:]):
        np.testing.assert_array_equal(earlier.keep_after, later.keep_before)


def test_subsections_split_the_section_and_run_in_order(film):
    for step in film.steps:
        members = np.concatenate([p.members for p in step.passes])
        assert len(members) == len(np.unique(members)), "a strand belongs to one subsection"
        assert np.array_equal(np.sort(members), np.flatnonzero(step.strand["moving"]))
        assert step.changed.any() and step.strand["moving"][step.changed].all()
        assert [p.detail for p in step.passes] == [k < step.detail_passes for k in range(len(step.passes))]
        assert all(a.start < b.start for a, b in zip(step.passes, step.passes[1:]))
        assert max(p.end for p in step.passes) <= step.duration


def test_each_strand_is_combed_cut_and_released_in_its_pass(film):
    for step in film.steps:
        st = step.strand
        for p in step.passes:
            m = p.members
            assert np.all(st["t_lift"][m] >= p.at(sc.COMB[0]) - 1e-9) and np.all(st["t_lift"][m] < p.at(sc.COMB[1]))
            cut = step.changed[m]
            assert np.all(st["t_cut"][m][cut] >= p.at(sc.CUT[0]) - 1e-9) and np.all(st["t_cut"][m][cut] <= p.at(sc.CUT[1]) + 1e-9)
            assert np.all(st["t_cut"][m][~cut] == sc.NEVER)
            assert np.all(st["t_release"][m] >= p.at(sc.RELEASE) - 1e-9) and np.all(st["t_release"][m] > st["t_lift"][m] + st["comb_time"][m])
            if step.kind == "held":
                np.testing.assert_allclose(np.linalg.norm(st["direction"][m], axis=1), 1, atol=1e-9)
                assert np.all(st["finger_arc"][m][cut] < step.keep_after[m][cut])        # the fingers hold on the root side of the cut
            assert np.isfinite(p.comb_path).all() and p.half_width > 0
            assert abs(np.dot(p.axis, p.normal)) < 1e-9 and abs(np.dot(p.axis, p.hair)) < 1e-6


def test_waiting_subsections_are_clipped_until_their_turn(film):
    outline = film.steps[0]
    assert len(outline.passes) > 1
    assert not outline.passes[0].clipped and all(p.clipped for p in outline.passes[1:])
    for p in outline.passes[1:]:
        assert np.all(outline.strand["t_drop"][p.members] == p.start)
        assert np.all(outline.strand["t_lift"][p.members] > p.start + sc.DROP * p.scale - 1e-9)
    assert not any(step.strand["clipped"].any() for step in film.steps[1:])


def test_timeline_covers_the_whole_film(film):
    assert film.duration == pytest.approx(sc.INTRO + sc.SECTIONS + sum(step.duration for step in film.steps) + sc.OUTRO)
    assert sc.moment(film, 0)[0] == "intro" and sc.moment(film, sc.INTRO + .1)[0] == "sections"
    assert sc.moment(film, film.duration - 1e-3)[0] == "outro"
    for step, start in zip(film.steps, film.step_start):
        kind, found, local = sc.moment(film, start + 1e-6)
        assert kind == "step" and found is step and local == pytest.approx(1e-6)


def test_camera_moves_without_jumps(film):
    views = [sc.camera(film, t) for t in np.arange(0, film.duration, 1 / 30)]
    assert np.abs(np.diff([view[0] for view in views])).max() < 9, "degrees per frame"
    assert np.abs(np.diff([view[1] for view in views])).max() < 1.5
    assert np.linalg.norm(np.diff([view[2] for view in views], axis=0), axis=1).max() < .012
    assert np.abs(np.diff([view[3] for view in views])).max() < .012


def test_props_follow_the_pass(film):
    from hair_ops.film.render import props
    p = film.steps[1].passes[0]
    combing, holding, cutting = (props(p, p.at(t), "held") for t in (.5, .9, 1.6))
    assert combing["comb"] is not None and combing["hand"] is None and combing["scissors"] is None
    assert holding["hand"] is not None and holding["scissors"] is None
    assert cutting["hand"] is not None and len(cutting["scissors"]) == 2
    assert all(value is None for value in props(p, p.at(sc.RELEASE + 1.), "held").values())


def test_captions_keep_numbers_with_their_units(film):
    pytest.importorskip("PIL")
    from hair_ops.film.overlay import Overlay
    try:
        overlay = Overlay(film, (1920, 1080))
    except RuntimeError as error:
        pytest.skip(str(error))
    for t in (sc.INTRO * .5, sc.INTRO + 2., film.step_start[0] + 3., film.duration - 2.):
        finished = overlay.apply(np.zeros((1080, 1920, 3), dtype=np.uint8), t, anchors=[("zone", (900., 400.), "后区", 1.)])
        assert finished.shape == (1080, 1920, 3) and finished.dtype == np.uint8 and finished.max() > 150
    lines = overlay.wrap("头发自然下垂，沿鼻尖下方 110 mm 的剪线剪齐，剪线向后每 10 cm 升高 1.8 cm。", 30, 470)
    assert len(lines) > 1 and "".join(lines).replace(" ", "") == "头发自然下垂，沿鼻尖下方110mm的剪线剪齐，剪线向后每10cm升高1.8cm。"
    assert all(overlay.measure(line, 30) <= 470 for line in lines)
    for whole in ("110 mm", "10 cm", "1.8 cm"):
        assert any(whole in line for line in lines)
    assert not any(line[0] in "，。" for line in lines)


def test_hand_and_comb_meshes_are_closed_and_sized():
    from hair_ops.film.render import comb_mesh, hand_mesh
    hand, comb = hand_mesh(), comb_mesh()
    assert hand.shape[1] == comb.shape[1] == 6 and len(hand) % 3 == 0 and np.isfinite(hand).all()
    extent = np.ptp(hand[:, :3], axis=0)
    assert .15 < extent[0] < .25 and .06 < extent[1] < .12                       # a hand, not a forearm
    np.testing.assert_allclose(np.linalg.norm(hand[:, 3:], axis=1), 1, atol=1e-5)
    assert abs(np.ptp(comb[:, 0]) - .145) < .01


@pytest.fixture(scope="module")
def renderer(film):
    pytest.importorskip("moderngl")
    pytest.importorskip("PIL")
    from hair_ops.film.render import Renderer
    try:
        return Renderer(film, 320, 180, supersample=1, shadow_size=512)
    except Exception as error:                      # no usable OpenGL on this machine
        pytest.skip(f"no offscreen OpenGL: {error}")


def test_frames_depend_only_on_time(film, renderer):
    p = film.steps[1].passes[0]
    during = film.step_start[1] + p.at(1.6)
    first = renderer.render(during)
    assert first.shape == (180, 320, 3) and first.dtype == np.uint8 and first.std() > 5
    renderer.render(film.duration - 1)
    renderer.render(sc.INTRO + 1.)
    np.testing.assert_array_equal(renderer.render(during), first)


def test_lifting_moves_the_subsection(film, renderer):
    p = film.steps[1].passes[0]
    start = film.step_start[1]
    resting = renderer.render(start + p.at(0.)).astype(int)
    held = renderer.render(start + p.at(1.15)).astype(int)
    assert (np.abs(resting - held).sum(axis=2) > 30).mean() > .005


def test_the_cut_is_visible(film, renderer):
    before = renderer.render(1., keep=film.sample.length, key="original").astype(int)
    after = renderer.render(1., keep=film.final_keep, key="final").astype(int)
    assert (np.abs(before - after).sum(axis=2) > 30).mean() > .005


def test_film_is_written(dome, tmp_path):
    pytest.importorskip("moderngl")
    pytest.importorskip("imageio_ffmpeg")
    from hair_ops import io
    from hair_ops.film.__main__ import main
    from hair_ops.film.render import offscreen_context
    try:
        offscreen_context().release()
        from hair_ops.film.overlay import find_font
        find_font()
    except Exception as error:
        pytest.skip(f"cannot render here: {error}")
    plan, script = tmp_path / "plan.json", tmp_path / "script.json"
    io.save_json(plan, plan_of(dome["asset_id"], OPERATIONS[0]))
    io.save_json(script, SCRIPT)
    out = tmp_path / "cut.mp4"
    assert main(["--asset-config", str(dome["config"]), "--root", str(dome["root"]), "--plan", str(plan), "--script", str(script),
                 "--out", str(out), "--strands", "0", "--size", "320x180", "--supersample", "1", "--fps", "2", "--workers", "2"]) == 0
    assert out.stat().st_size > 10_000 and not (tmp_path / "cut_work" / "frames").exists()
