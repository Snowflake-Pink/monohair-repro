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
]
CUTS = [operation for operation in OPERATIONS if operation["id"] in ("outline", "layers", "crown")]


@pytest.fixture(scope="module")
def dome(tmp_path_factory):
    return make_dome(tmp_path_factory.mktemp("film"))


@pytest.fixture(scope="module")
def film(dome):
    return sc.build(load_asset(dome["config"], dome["root"]), plan_of(dome["asset_id"], *OPERATIONS))


def test_steps_are_the_cuts_that_change_something(film):
    assert [step.operation["id"] for step in film.steps] == ["outline", "layers", "crown"]
    assert film.skipped == ["colour", "nothing"]
    assert [step.held for step in film.steps] == [False, True, True]


def test_the_film_ends_at_the_lengths_the_plan_gives(film):
    np.testing.assert_allclose(film.steps[-1].keep_after, keep_lengths(film.sample, CUTS), atol=1e-12)
    for earlier, later in zip(film.steps, film.steps[1:]):
        np.testing.assert_array_equal(earlier.keep_after, later.keep_before)


def test_every_strand_is_cut_while_the_scissors_pass(film):
    for step in film.steps:
        moving = step.cut_time < sc.NEVER
        assert step.changed.any() and moving[step.changed].all() and moving[step.lifted].all()
        assert step.cut_time[moving].min() >= step.cut_begin - 1e-9
        assert step.cut_time[moving].max() <= step.cut_begin + step.sweep + 1e-9
        assert step.lifted.any() == step.held
        if step.held:
            np.testing.assert_allclose(np.linalg.norm(step.direction[step.lifted], axis=1), 1, atol=1e-9)
        assert np.isfinite(step.path).all() and np.isfinite(step.path_axis).all()


def test_timeline_covers_the_whole_film(film):
    assert film.duration == pytest.approx(sc.INTRO + sum(step.duration for step in film.steps) + sc.OUTRO)
    assert sc.moment(film, 0)[0] == "intro" and sc.moment(film, film.duration - 1e-3)[0] == "outro"
    start = sc.INTRO
    for step in film.steps:
        kind, found, local = sc.moment(film, start + 1e-6)
        assert kind == "step" and found is step and local == pytest.approx(1e-6)
        start += step.duration


def test_camera_moves_without_jumps(film):
    times = np.arange(0, film.duration, 1 / 30)
    views = [sc.camera(film, t) for t in times]
    turn = np.abs((np.diff([view[0] for view in views]) + 180) % 360 - 180)        # whole turns are the same view
    assert turn.max() < 9, "degrees per frame"
    assert np.abs(np.diff([view[1] for view in views])).max() < 1
    assert np.linalg.norm(np.diff([view[2] for view in views], axis=0), axis=1).max() < .01
    assert np.abs(np.diff([view[3] for view in views])).max() < .01


def test_captions_keep_numbers_with_their_units(film):
    pytest.importorskip("PIL")
    from hair_ops.film.overlay import Overlay
    try:
        overlay = Overlay(film, (1920, 1080))
    except RuntimeError as error:
        pytest.skip(str(error))
    finished = overlay.apply(np.zeros((1080, 1920, 3), dtype=np.uint8), sc.INTRO + 2.)
    assert finished.shape == (1080, 1920, 3) and finished.dtype == np.uint8 and finished.max() > 150
    lines = overlay.wrap("头发自然下垂，沿鼻尖下方 110 mm 的剪线剪齐，剪线向后每 10 cm 升高 1.8 cm。", 30, 470)
    assert len(lines) > 1 and "".join(lines).replace(" ", "") == "头发自然下垂，沿鼻尖下方110mm的剪线剪齐，剪线向后每10cm升高1.8cm。"
    assert all(overlay.measure(line, 30) <= 470 for line in lines)
    for whole in ("110 mm", "10 cm", "1.8 cm"):
        assert any(whole in line for line in lines)
    assert not any(line[0] in "，。" for line in lines)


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
    during = sc.INTRO + film.steps[0].cut_begin + film.steps[0].sweep / 2
    first = renderer.render(during)
    assert first.shape == (180, 320, 3) and first.dtype == np.uint8 and first.std() > 5
    renderer.render(film.duration - 1)
    renderer.render(1.)
    np.testing.assert_array_equal(renderer.render(during), first)


def test_the_cut_is_visible(film, renderer):
    before = renderer.render(1., keep=film.sample.length, key="original").astype(int)
    after = renderer.render(1., keep=film.steps[-1].keep_after, key="final").astype(int)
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
    plan = tmp_path / "plan.json"
    io.save_json(plan, plan_of(dome["asset_id"], *CUTS[:1]))
    out = tmp_path / "cut.mp4"
    assert main(["--asset-config", str(dome["config"]), "--root", str(dome["root"]), "--plan", str(plan), "--out", str(out), "--strands", "0",
                 "--size", "320x180", "--supersample", "1", "--fps", "3", "--workers", "2"]) == 0
    assert out.stat().st_size > 10_000 and not (tmp_path / "cut_work" / "frames").exists()
