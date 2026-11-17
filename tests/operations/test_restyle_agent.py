import numpy as np
import pytest

from hair_ops import io
from hair_ops import perm_shape as ps
from hair_ops.model import load_asset
from hair_ops.plan import validate_plan
from hair_ops.planner.sample import from_state
from planner_assets import make_dome


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    """A long dome and, on the same head, a short curly one; prepared for the restyle agent environment."""
    from hair_ops.agent.restyle_env import prepare
    root = tmp_path_factory.mktemp("restyle_agent")
    source = make_dome(root, strands=300, seed=3, asset_id="long")
    target = make_dome(root, strands=300, seed=5, asset_id="curly")
    state = load_asset(target["config"], root)
    sample = from_state(state)
    keep = np.minimum(sample.length, .07 + .03 * np.random.default_rng(1).random(sample.count))
    curly = ps.settle(ps.resample(sample, keep), keep, sample.normals, radius=.007, pitch=.05, start_m=.015, lift_deg=15,
                      clump=ps.clumps(sample.roots, .02))
    points, offsets = io.pack(list(io.native(curly.reshape(-1, 3), state.shift).reshape(curly.shape)))
    io.write_hair(root / "assets" / "curly" / "source.hair", points.astype(np.float32), offsets)
    prepare(source["config"], target["config"], root / "prep", root=root, log=lambda *_: None)
    return root


def open_session(root, name, **kw):
    from hair_ops.agent.restyle_env import RestyleSession
    return RestyleSession(root / "prep", root / name, eval_strands=200, **kw)


def test_agent_commits_every_step_and_finalizes_a_filmable_plan(prepared):
    s = open_session(prepared, "s1")
    info = s.call("inspect")
    assert info["ok"] and info["zones"] and info["now_vs_target"]["iou_mean"] >= 0
    suggestion = s.call("suggest_cut", {"margin_mm": 10})
    assert suggestion["ok"] and s.call("preview_cut", {"suggestion": suggestion["suggestion"]})["ok"]
    assert s.call("add_cut", {"suggestion": suggestion["suggestion"]})["step"] == "c01"
    assert s.call("add_cut", {"operation": {"type": "cut_length", "length_mm": 150}})["step"] == "c02"
    both = s.call("add_cut", {"suggestion": suggestion["suggestion"], "operation": {"type": "cut_length", "length_mm": 1}})
    assert not both["ok"]
    rods = s.call("suggest_perm")["zones"]
    zones = [{"zone": z, "rod_diameter_mm": v["suggested_rod_mm"], "pitch_mm": v["suggested_pitch_mm"], "placement": v["suggested_placement"]}
             for z, v in rods.items()]
    assert s.call("set_perm", {"zones": zones})["ok"]
    late = s.call("add_cut", {"operation": {"type": "cut_length", "length_mm": 100}})
    assert not late["ok"] and "顺序" in late["error"]
    assert not s.call("set_perm", {"zones": []})["ok"]                       # once only
    assert s.call("set_styling", {"follow_target_flow": True})["ok"]
    trim = s.call("add_trim", {"margin_mm": 5})
    assert trim["ok"] and 0 <= trim["trimmed_fraction"] <= 1
    early = s.call("finalize", {"summary": "x"})
    assert not early["ok"] and "evaluate" in early["error"]
    check = s.call("evaluate")
    assert check["ok"] and 0 <= check["iou_mean"] <= 1 and [row["kind"] for row in check["plan"]] == ["剪发", "剪发", "烫发", "定型", "干剪修形"]
    done = s.call("finalize", {"summary": "测试"})
    assert done["ok"] and done["status"] == "finalized" and 0 <= done["iou_mean"] <= 1
    out = prepared / "s1" / "final"
    plan = validate_plan(io.read_json(out / "plan.json"))
    kinds = [op["type"] for op in plan["operations"]]
    assert kinds.count("perm") == len(zones) and plan["operations"][-1]["length_map"] == "trim_1.npz"
    report = io.read_json(out / "report.json")
    assert report["without_styling"] is not None and report["planning"]["agent"]["cut_sources"] == ["s01", "own"]
    assert (out / "styled_paths.npz").is_file() and (out / "result_asset.json").is_file()
    # the film reads the agent's plan like the planner's
    from hair_ops.film import scene as sc
    from hair_ops.film.restyle_film import script_for
    from hair_ops.planner.forward import use_length_maps
    use_length_maps(plan, out)
    state = load_asset(report["source"], prepared)
    film = sc.build(state, plan, script=script_for(plan, state, report, out / "styled_paths.npz"))
    assert [step.kind for step in film.steps].count("perm") == 1


def test_undo_and_budgets(prepared):
    from hair_ops.agent.restyle_env import RestyleLimits
    from hair_ops.agent.session import SessionError
    s = open_session(prepared, "s2", limits=RestyleLimits(max_tool_calls=4))
    assert s.call("add_cut", {"operation": {"type": "cut_length", "length_mm": 150}})["ok"]
    assert s.call("undo")["plan"] == []
    assert not s.call("undo")["ok"]
    assert s.call("set_styling", {"follow_target_flow": False})["ok"]
    with pytest.raises(SessionError):
        s.call("evaluate")
    assert io.read_json(prepared / "s2" / "session.json")["status"] == "aborted"


def test_session_finds_relative_assets_from_any_working_directory(prepared, tmp_path, monkeypatch):
    from hair_ops.agent.restyle_env import prepare
    monkeypatch.chdir(prepared)
    prepare("assets/long/asset.json", "assets/curly/asset.json", prepared / "prep_relative", log=lambda *_: None)
    monkeypatch.chdir(tmp_path)                                   # the tool server's working directory is elsewhere
    from hair_ops.agent.restyle_env import RestyleSession
    s = RestyleSession(prepared / "prep_relative", tmp_path / "s3", eval_strands=200)
    assert s.call("inspect")["ok"]


def test_mcp_server_serves_the_restyle_tools(prepared, tmp_path):
    import io as text_io
    import json
    from hair_ops.agent import mcp_server
    args = mcp_server.parser().parse_args(["--env", "restyle", "--prepared", str(prepared / "prep"), "--out", str(tmp_path / "s"),
                                           "--eval-strands", "200"])
    out = text_io.StringIO()
    mcp_server.serve(args, [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n",
                            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "suggest_perm", "arguments": {}}}) + "\n"], out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert "set_perm" in [t["name"] for t in replies[0]["result"]["tools"]]
    assert not replies[1]["result"]["isError"]


def test_dry_trims_together_take_at_most_the_cap(prepared):
    from hair_ops.planner.forward import keep_lengths, use_length_maps
    s = open_session(prepared, "s4", trim_cap_mm=5.)
    assert s.call("set_styling", {"follow_target_flow": True})["ok"]
    first = s.call("add_trim", {})
    second = s.call("add_trim", {"margin_mm": 0})
    assert first["ok"] and second["ok"] and first["limited_by_cap_fraction"] > 0
    trims = s.parts()[3]
    use_length_maps({"operations": trims}, s.out / "trims")
    final = keep_lengths(s.full, trims, start=s.full.length)
    assert (s.full.length - final).max() <= .005 + 1e-9                    # two trims, still 5 mm at most
    assert "5 mm" in s.call("inspect")["operations"]["trim"]["cap"]


def test_hidden_rod_suggestion_and_the_rod_table(prepared):
    from hair_ops.agent.restyle_env import TOOLS
    s = open_session(prepared, "s5", tools=[n for n in TOOLS if n != "suggest_perm"])
    perm = s.call("inspect")["operations"]["perm"]
    assert "没有卷杠建议" in perm["tool"] and len(perm["rod_table"]) >= 5
    radii = [row["settled_curl_radius_mm"] for row in perm["rod_table"]]
    assert radii == sorted(radii)                                          # bigger rods, looser curls


def test_mcp_server_sends_pictures_as_images(tmp_path):
    import base64
    from hair_ops.agent import mcp_server
    picture = tmp_path / "p.jpg"
    picture.write_bytes(b"\xff\xd8\xff\xe0jpeg")
    server = mcp_server.Server.__new__(mcp_server.Server)
    server.names, server.tools = ["render"], {"render": ({"description": "", "input_schema": {}}, None)}
    server.call = lambda name, arguments: {"ok": True, "image": str(picture), "views": ["正面"]}
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "render", "arguments": {}}})
    text, image = reply["result"]["content"]
    assert "image" not in text["text"] and base64.b64decode(image["data"]) == picture.read_bytes() and image["mimeType"] == "image/jpeg"


def test_render_shows_the_result_above_the_target(prepared):
    pytest.importorskip("moderngl")
    s = open_session(prepared, "s6")
    try:
        result = s.call("render")
    except Exception as error:                                             # no usable OpenGL here
        pytest.skip(f"no offscreen OpenGL: {error}")
    if not result["ok"]:
        pytest.skip(f"no offscreen OpenGL: {result['error']}")
    from PIL import Image
    picture = Image.open(result["image"])
    assert picture.size[0] > picture.size[1] and result["views"] == ["正面", "侧面", "背面", "顶面"]
