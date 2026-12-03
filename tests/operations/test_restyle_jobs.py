"""The workbench's restyle jobs: a real planning run on small synthetic domes, the checks on requests, byte ranges."""
import io as stdio
import time

import numpy as np
import pytest

from hair_ops import io, perm_shape as ps
from hair_ops.model import load_asset
from hair_ops.planner.sample import from_state
from hair_ops.restyle_jobs import RestyleJobs
from hair_ops import restyle_http
from planner_assets import make_dome


@pytest.fixture(scope="module")
def domes(tmp_path_factory):
    """A long wavy dome and a short curly one on the same head (as in test_restyle)."""
    root = tmp_path_factory.mktemp("restyle_jobs")
    long = make_dome(root, strands=300, seed=3, asset_id="long")
    curly = make_dome(root, strands=300, seed=5, asset_id="curly")
    state = load_asset(curly["config"], root)
    sample = from_state(state)
    keep = np.minimum(sample.length, .07 + .03 * np.random.default_rng(1).random(sample.count))
    shapes = ps.settle(ps.resample(sample, keep), keep, sample.normals, radius=.007, pitch=.05, start_m=.015, lift_deg=15,
                       clump=ps.clumps(sample.roots, .02))
    points, offsets = io.pack(list(io.native(shapes.reshape(-1, 3), state.shift).reshape(shapes.shape)))
    io.write_hair(root / "assets/curly/source.hair", points.astype(np.float32), offsets)
    return root, {"long": long["config"], "curly": curly["config"]}


def wait(jobs, job_id, seconds=600):
    began = time.time()
    while time.time() - began < seconds:
        state = jobs.snapshot(job_id)
        if state["status"] not in ("queued", "running"):
            return state
        time.sleep(.5)
    raise AssertionError("job did not finish")


@pytest.fixture(scope="module")
def planned(domes):
    root, assets = domes
    jobs = RestyleJobs(root, assets=lambda: assets, settings={"CLAUDE_BIN": "/nonexistent/claude"})
    started = jobs.create_plan({"asset_id": "long", "target_id": "curly", "planner": "solver", "perm": True})
    state = wait(jobs, started["id"])
    yield root, assets, jobs, state
    jobs.close()


def test_a_planning_job_runs_the_planner_and_summarises_what_the_editor_can_run(planned):
    root, assets, jobs, state = planned
    assert state["status"] == "completed", state["message"] + "\n" + "\n".join(state["log"][-20:])
    summary = state["summary"]
    kinds = [step["type"] for step in summary["steps"]]
    assert "perm" in kinds and kinds[-1] == "cut_length" and summary["has_dry_trim"] and summary["perm"]
    assert summary["steps"][-1]["editable"] is False and all(s["editable"] for s in summary["steps"][:-1])
    editable = summary["editable_plan"]["operations"]
    assert editable and all("length_map" not in op for op in editable) and len(editable) == len(summary["steps"]) - 1
    assert summary["metrics"]["result"]["iou_mean"] > summary["metrics"]["before"]["iou_mean"]
    assert jobs.artifact(state["id"], "plan.json").is_file() and "result_dir" not in state
    with pytest.raises(ValueError):
        jobs.artifact(state["id"], "../state.json")


def test_a_finished_plan_gets_a_3d_track_and_requests_for_tracks_are_checked(planned):
    root, assets, jobs, state = planned
    started = jobs.create_track({"plan_job": state["id"]})
    done = wait(jobs, started["id"])
    assert done["status"] == "completed" and done["kind"] == "track" and done["track"] and done["plan_job"] == state["id"], done["message"]
    manifest = io.read_json(jobs.artifact(done["id"], "track.json"))
    assert manifest["masks"]["stages"][-1]["key"] == "result" and manifest["target"]["strands"] > 0
    assert jobs.artifact(done["id"], "track.bin").stat().st_size == sum(a["bytes"] for a in manifest["arrays"].values())
    assert any(item["id"] == done["id"] and item["track"] for item in jobs.history())
    cut = {"schema_version": "1.0", "asset_id": "long", "units": "mm", "coordinate_system": "blender_z_up_centered_v1",
           "operations": [{"id": "even", "type": "cut_length", "length_mm": 150, "selection": {"regions": ["all"]}}]}
    editor = wait(jobs, jobs.create_track({"asset_id": "long", "plan": cut})["id"])
    assert editor["status"] == "completed" and editor["source"] == "editor" and io.read_json(jobs.artifact(editor["id"], "track.json"))["masks"] is None
    assert io.read_json(jobs.artifact(editor["id"], "plan.json"))["operations"][0]["id"] == "even"
    for body in ({"plan_job": state["id"], "quality": "full"}, {"asset_id": "long"}, {}):
        with pytest.raises(ValueError, match="3D 演示"):
            jobs.create_track(body)
    with pytest.raises(ValueError):
        jobs.create_track({"asset_id": "long", "plan": {**cut, "operations": [{"id": "d", "type": "dye", "selection": {"regions": ["all"]}, "color": "#a78bfa"}]}})
    with pytest.raises(ValueError, match="track"):
        jobs.create_plan({"asset_id": "long", "target_id": "curly", "track": "yes"})


def test_finished_jobs_survive_a_restart(planned):
    root, assets, jobs, state = planned
    again = RestyleJobs(root, assets=lambda: assets, settings={})
    try:
        assert again.snapshot(state["id"])["status"] == "completed"
        assert any(item["id"] == state["id"] and item["kind"] == "plan" for item in again.history())
    finally:
        again.close()


def test_requests_are_checked_before_anything_runs(planned):
    root, assets, jobs, state = planned
    for body, message in (({"asset_id": "long", "target_id": "long"}, "另一份"),
                          ({"asset_id": "long", "target_id": "nope"}, "目标发型"),
                          ({"asset_id": "long", "target_id": "curly", "planner": "magic"}, "solver"),
                          ({"asset_id": "long", "target_id": "curly", "path": "/etc"}, "字段"),
                          ({"asset_id": "long", "target_id": "curly", "planner": "agent"}, "claude")):
        with pytest.raises(ValueError, match=message):
            jobs.create_plan(body)
    with pytest.raises(ValueError, match="质量"):
        jobs.create_film({"plan_job": state["id"], "quality": "8k"})
    with pytest.raises(FileNotFoundError):
        jobs.create_film({"plan_job": "0" * 32})
    dye_only = {"schema_version": "1.0", "asset_id": "long", "units": "mm", "coordinate_system": "blender_z_up_centered_v1",
                "operations": [{"id": "dye_1", "type": "dye", "selection": {"regions": ["all"]}, "color": "#a78bfa"}]}
    with pytest.raises(ValueError):
        jobs.create_film({"asset_id": "long", "plan": dye_only})
    caps = jobs.capabilities()
    assert caps["solver"] and not caps["agent"] and "CLAUDE_BIN" in caps["agent_reason"] and caps["workers"] >= 1


class FakeHandler:
    def __init__(self, header):
        self.headers, self.command, self.sent, self.wfile = {"Range": header} if header else {}, "GET", [], stdio.BytesIO()
    def send_response(self, code): self.sent.append(("status", code))
    def send_header(self, key, value): self.sent.append((key, value))
    def end_headers(self): pass


@pytest.mark.parametrize("header,status,body", [(None, 200, b"0123456789"), ("bytes=2-5", 206, b"2345"), ("bytes=7-", 206, b"789"),
                                                 ("bytes=-3", 206, b"789"), ("bytes=20-", 416, b"")])
def test_videos_are_served_with_byte_ranges(tmp_path, header, status, body):
    file = tmp_path / "film_preview.mp4"
    file.write_bytes(b"0123456789")
    handler = FakeHandler(header)
    restyle_http.send(handler, file)
    assert ("status", status) in handler.sent and handler.wfile.getvalue() == body
    if status == 206:
        assert ("Content-Range", f"bytes {body[:1].decode()}-{body[-1:].decode()}/10") in handler.sent


def test_target_style_keeps_its_report(tmp_path):
    from hair_ops.target_style import TargetStyle
    style = TargetStyle("t", np.ones(3), np.zeros(3), np.zeros(3), np.ones(3), np.eye(4), None,
                        {"target": "t", "length_mm": {"p10": 50., "p50": 90., "p90": 140.}})
    style.save(tmp_path / "style.npz")
    assert TargetStyle.load(tmp_path / "style.npz").report == style.report      # the film's target clip reads it


def test_demos_install_from_finished_results_and_stay_out_of_the_history(planned, tmp_path):
    import subprocess
    from hair_ops.restyle_jobs import _ffmpeg, install_demos
    root, assets, jobs, state = planned
    film = tmp_path / "film.mp4"                       # a stand-in video: its length does not match the chapters
    subprocess.run([_ffmpeg(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x180:rate=10",
                    "-pix_fmt", "yuv420p", str(film)], check=True)
    plan = {"schema_version": "1.0", "asset_id": "long", "units": "mm", "coordinate_system": "blender_z_up_centered_v1",
            "operations": [{"id": "even", "type": "cut_length", "length_mm": 150, "selection": {"regions": ["all"]}}]}
    io.save_json(tmp_path / "plan.json", plan)
    manifest = tmp_path / "demos.json"
    io.save_json(manifest, {"demos": [
        {"key": "solver", "order": 2, "title": "规划器示例", "blurb": "b", "restyle": str(root / "runs/restyle_web" / state["id"] / "plan"),
         "film": str(film)},
        {"key": "editor", "order": 1, "title": "编辑器示例", "plan": str(tmp_path / "plan.json"), "asset_config": str(assets["long"]),
         "strands": 0, "film": str(film)},
        {"key": "absent", "title": "不在本机", "restyle": "runs/nowhere", "film": "runs/nowhere.mp4"}]})
    lines, out = [], tmp_path / "demos"
    assert install_demos(root, manifest, out=out, height=0, log=lines.append) == ["solver", "editor"]
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("state.json")) == ["editor/film/state.json", "editor/track/state.json",
                                                                                     "solver/film/state.json", "solver/plan/state.json"]
    assert (out / "solver/plan/track.bin").is_file() and (out / "editor/track/track.json").is_file()
    assert not any(str(root) in p.read_text() for p in (out / "solver/plan").glob("*.json"))   # no machine paths in what is committed
    assert any("absent" in line and "not on this machine" in line for line in lines)
    assert any("left out" in line for line in lines)                      # mismatched chapters are not attached
    again = RestyleJobs(root, assets=lambda: assets, settings={}, demo_folder=out)
    try:
        cards = again.demos()
        assert [c["key"] for c in cards] == ["editor", "solver"]
        editor, solver = cards
        assert editor["kind"] == "editor" and editor["plan_id"] is None and editor["steps"] == 1
        assert solver["track_id"] == solver["plan_id"] and again.snapshot(editor["track_id"])["kind"] == "track"
        assert io.read_json(again.artifact(solver["track_id"], "track.json"))["target"]["strands"] > 0
        assert again.artifact(editor["track_id"], "track.bin").is_file() and again.artifact(editor["track_id"], "plan.json").is_file()
        assert solver["kind"] == "restyle" and solver["iou"][1] > solver["iou"][0] and solver["poster"].endswith("poster.jpg")
        assert again.snapshot(solver["plan_id"])["summary"]["steps"] and again.artifact(solver["film_id"], "poster.jpg").stat().st_size
        assert again.artifact(editor["film_id"], "plan.json").is_file()   # the editor can load it back
        film_state = again.snapshot(solver["film_id"])
        assert film_state["plan_job"] == solver["plan_id"] and film_state["chapters"] is None and film_state["duration_s"] == pytest.approx(3, abs=.2)
        demo_ids = {solver["plan_id"], solver["film_id"], editor["film_id"], editor["track_id"]}
        assert not demo_ids & {item["id"] for item in again.history()}
        assert again.snapshot(solver["plan_id"])["renderable"]                # the full result is still on this machine
        install_demos(root, manifest, out=out, height=0, only=["solver"], log=lambda *_: None)
        reloaded = RestyleJobs(root, assets=lambda: assets, settings={}, demo_folder=out)
        assert {c["film_id"] for c in reloaded.demos()} == {solver["film_id"], editor["film_id"]}
        reloaded.close()

        # a fresh clone: the demo folder alone, without the data root it was made from
        clone = tmp_path / "clone"
        clone.mkdir()
        fresh = RestyleJobs(clone, assets=dict, settings={}, demo_folder=out)
        plan_state = fresh.snapshot(solver["plan_id"])
        assert plan_state["renderable"] is False and plan_state["summary"]["steps"]
        assert fresh.artifact(solver["plan_id"], "plan.json").parent == out / "solver/plan"
        with pytest.raises(ValueError, match="完整规划数据"):
            fresh.create_film({"plan_job": solver["plan_id"], "quality": "preview"})
        before = sorted((p, p.stat().st_mtime_ns) for p in out.rglob("*"))
        fresh.close()
        assert sorted((p, p.stat().st_mtime_ns) for p in out.rglob("*")) == before      # read-only
        assert not (clone / "runs").exists() or not any((clone / "runs").rglob("state.json"))
    finally:
        again.close()


def test_fetched_demo_data_lands_in_place_without_overwriting(tmp_path):
    from hair_ops.restyle_jobs import place_fetched
    source, root = tmp_path / "download", tmp_path / "root"
    for rel, text in (("assets/a/asset.json", "{}"), ("runs/restyle/x/plan.json", "{}"), ("assets/b/hair.hair", "new!")):
        (source / rel).parent.mkdir(parents=True, exist_ok=True)
        (source / rel).write_text(text)
    (root / "assets/b").mkdir(parents=True)
    (root / "assets/b/hair.hair").write_text("my own version")    # a local version: kept, reported
    notes = []
    placed, different = place_fetched(source, root, log=notes.append)
    assert placed == ["assets/a/asset.json", "runs/restyle/x/plan.json"] and different == ["assets/b/hair.hair"]
    assert (root / "assets/b/hair.hair").read_text() == "my own version" and notes == ["kept the local version: assets/b/hair.hair"]
    (source / "elsewhere").mkdir()
    (source / "elsewhere/x.txt").write_text("x")
    with pytest.raises(ValueError, match="unexpected path"):
        place_fetched(source, root)
