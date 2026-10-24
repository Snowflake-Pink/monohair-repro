"""Local HTTP boundary, background jobs, and genuine tiny-asset cutting."""
import hashlib
from email.parser import BytesHeaderParser
import io
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import haircut_demo_server as demo
import haircut_demo_data as real_data
import haircut_tool as core


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class Data:
    def __init__(self, root):
        self.root = root
        self.exports = 0
        self.release = None

    def catalog(self):
        return [{"id": "original", "asset_id": "big_wavy1", "label": "原始",
                 "after_path": "assets/big_wavy1/source.hair", "description": "真实测试资产"}]

    def export_dataset(self, asset_id, after_path, out_dir, **kwargs):
        self.exports += 1
        if self.release:
            assert self.release.wait(5)
        out_dir.mkdir(parents=True, exist_ok=True)
        save(out_dir / "dataset.json", {"asset_id": asset_id, "binary_file": "geometry.bin"})
        (out_dir / "geometry.bin").write_bytes(b"0123456789")
        return {"dataset_path": str(out_dir / "dataset.json"), "binary_path": str(out_dir / "geometry.bin")}


@pytest.fixture
def backend(tmp_path):
    data = Data(tmp_path)
    backend = demo.DemoBackend(tmp_path, data_module=data, core_module=core)
    source = tmp_path / "assets" / "big_wavy1" / "source.hair"
    core.write_hair(source, np.array([[0, 1.1, .05], [0, 1.0, .05], [0, .7, .05],
                                     [.03, 1.1, .02], [.03, 1.0, .02], [.03, .7, .02]], dtype=np.float32), np.array([0, 3, 6]))
    bust = source.parent / "bust.obj"
    bust.write_text("v -0.1 0.5 -0.1\nv 0.1 0.5 -0.1\nv 0.1 1.0 0.1\nv -0.1 1.0 0.1\nf 1 2 3\nf 1 3 4\n")
    save(source.parent / "asset.json", {"asset_id": "big_wavy1", "input_units": "m",
                                       "input_coordinate_system": "monohair_y_up", "hair_path": str(source), "bust_path": str(bust)})
    yield backend
    data.release and data.release.set()
    backend.close()


def completed(backend, response, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = backend.job(response["job_id"])
        if result["status"] in ("completed", "failed"):
            return result
        time.sleep(.01)
    pytest.fail("background job did not finish")


@pytest.mark.parametrize("patch", [
    {"asset_id": "../../secrets"}, {"operation": "delete"}, {"region": "crown"},
    {"cut_below_nose_mm": True}, {"cut_slope": float("nan")}, {"cut_slope": float("inf")},
    {"min_keep_length_mm": 0}, {"softness_mm": 21}, {"seed": -1}, {"seed": 1.5},
    {"seed": True}, {"seed": 2147483648}, {"path": ".env"}, {"display_strands": 10000000},
])
def test_invalid_geometry_inputs(patch):
    with pytest.raises(ValueError):
        demo.validate_cut({"asset_id": "big_wavy1", **patch})


def test_plane_rejects_soft_options_and_target_is_frozen():
    with pytest.raises(ValueError, match="平面"):
        demo.validate_cut({"asset_id": "big_wavy1", "operation": "cut_plane", "seed": 23})
    params = demo.validate_cut({"asset_id": "big_wavy1", "region": "back"})
    target = demo.make_target(params)
    assert target["region"] == "back"
    assert target["constraints"] == {"min_keep_length_mm": 30, "allow_length_increase": False, "preserve_roots": True}
    assert core.validate_target(target)["region"] == "back"


def test_singleflight_load_and_status_responsive(backend):
    backend.data.release = threading.Event()
    first = backend.load({"preset_id": "original"})
    assert backend.load({"preset_id": "original"}) == first
    status = backend.job(first["job_id"])
    assert status["status"] in ("queued", "running")
    assert backend.catalog()["model_calls"] == 0
    backend.data.release.set()
    result = completed(backend, first)
    assert result["status"] == "completed"
    assert backend.data.exports == 1
    assert result["result"]["dataset_url"].startswith("/data/")
    assert backend.load({"preset_id": "original"}) == first
    assert "after_path" not in backend.catalog()["presets"][0]


def test_persistent_cache_identity_stable_across_backend_restart(backend):
    expected = backend.dataset_location("original")
    restarted = demo.DemoBackend(backend.root, data_module=Data(backend.root), core_module=core)
    try:
        assert restarted.dataset_location("original") == expected
        assert expected[1].name == expected[0]
        assert len(expected[0]) == 32
        assert not expected[1].exists()  # Computing a key is read-only.
    finally:
        restarted.close()


def test_cache_identity_tracks_metadata_source_and_generator_changes(backend):
    original = backend.dataset_location("original")[0]
    source_folder = backend.root / "assets/big_wavy1"
    save(source_folder / "metrics.json", {"constraints_passed": True})
    with_metrics = backend.dataset_location("original")[0]
    assert with_metrics != original
    save(source_folder / "metrics.json", {"constraints_passed": False})
    assert backend.dataset_location("original")[0] != with_metrics
    code = backend.root / "exporter.py"
    code.write_text("VERSION = 1\n")
    backend.data.__file__ = str(code)
    first_code = backend.dataset_location("original")[0]
    code.write_text("VERSION = 2\n")
    assert backend.dataset_location("original")[0] != first_code
    before_source = backend.dataset_location("original")[0]
    with (source_folder / "bust.obj").open("a") as handle:
        handle.write("# source changed\n")
    assert backend.dataset_location("original")[0] != before_source


def test_real_exporter_reuses_validated_binary_after_backend_restart(backend, monkeypatch):
    monkeypatch.setattr(real_data, "REPO_ROOT", backend.root)
    monkeypatch.setattr(real_data, "ASSET_CONFIGS", {"big_wavy1": str(backend.root / "assets/big_wavy1/asset.json")})
    preset = backend.preset("original")
    adapter = SimpleNamespace(__file__=real_data.__file__, catalog=lambda: [preset], export_dataset=real_data.export_dataset)
    backend.data = adapter
    first = completed(backend, backend.load({"preset_id": "original"}))
    assert first["status"] == "completed", first
    dataset_id, folder = backend.dataset_location("original")
    binary = folder / "geometry.bin"
    stamp = binary.stat().st_mtime_ns
    expected = hashlib.sha256(binary.read_bytes()).hexdigest()
    restarted = demo.DemoBackend(backend.root, data_module=adapter, core_module=core)
    try:
        second = completed(restarted, restarted.load({"preset_id": "original"}))
        assert second["status"] == "completed", second
        assert second["result"]["dataset_url"] == first["result"]["dataset_url"]
        assert restarted.dataset_location("original")[0] == dataset_id
        assert binary.stat().st_mtime_ns == stamp
        assert hashlib.sha256(binary.read_bytes()).hexdigest() == expected
    finally:
        restarted.close()


def test_real_cut_uses_original_and_independent_evaluator(backend):
    source = backend.root / "assets/big_wavy1/source.hair"
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    response = backend.cut({"asset_id": "big_wavy1", "operation": "cut_plane", "region": "all",
                            "cut_below_nose_mm": 100, "cut_slope": 0, "min_keep_length_mm": 30})
    job = completed(backend, response)
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["metrics"]["constraints_passed"] is True
    assert result["metrics"]["target_status"] == "pass"
    assert result["metrics"]["cut_strands"] == 2
    assert result["metrics"]["max_root_displacement_mm"] == 0
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    saved = backend.output / "jobs" / response["job_id"]
    assert (saved / "target.json").is_file()
    assert (saved / "cut" / "metrics.json").is_file()
    assert backend.preset(result["preset_id"])["after_path"].endswith("after.hair")
    assert {item["kind"] for item in result["downloads"]} >= {"hair", "json"}


def test_evaluator_failure_retained_no_export_or_fabricated_pass(backend):
    def fail(*args):
        raise ValueError("fixed target changed since apply")
    backend.core = SimpleNamespace(apply_plan=core.apply_plan, evaluate_run=fail)
    result = completed(backend, backend.cut({"asset_id": "big_wavy1"}))
    assert result["status"] == "failed"
    assert "fixed target changed" in result["error"]
    assert "result" not in result
    assert backend.data.exports == 0
    assert [event["stage"] for event in result["events"]] == ["cut", "evaluate"]


def test_simulation_uses_real_offline_runner_and_registers_candidates(backend):
    response = backend.simulate({"asset_id": "big_wavy1", "operation": "cut_plane", "region": "all",
                                 "cut_below_nose_mm": 100, "cut_slope": 0, "min_keep_length_mm": 30})
    job = completed(backend, response)
    assert job["status"] == "completed", job
    result = job["result"]
    assert result["workflow"]["mode"] == "scripted_agent_simulation"
    assert result["workflow"]["model_calls"] == 0
    assert result["workflow"]["api_called"] is False
    assert len(result["candidates"]) == 2
    assert [item["metrics"]["target_status"] for item in result["candidates"]] == ["fail", "pass"]
    assert all(backend.preset(item["preset_id"]) for item in result["candidates"])
    assert completed(backend, backend.load({"preset_id": result["candidates"][0]["preset_id"]}))["status"] == "completed"


def restart(backend):
    return demo.DemoBackend(backend.root, data_module=Data(backend.root), core_module=core)


def test_custom_preset_survives_restart_with_original_parameters_and_downloads(backend):
    first = completed(backend, backend.cut({"asset_id": "big_wavy1", "cut_below_nose_mm": 110}))["result"]
    registry = json.loads((backend.output / "presets.json").read_text())
    assert registry["schema_version"] == 1
    assert registry["presets"][0]["id"] == first["preset_id"]
    assert registry["presets"][0]["sha256"]["after"] == first["metrics"]["after_sha256"]
    second = restart(backend)
    try:
        assert second.catalog()["rejected_presets"] == []
        result = completed(second, second.load({"preset_id": first["preset_id"]}))["result"]
        assert result["parameters"] == first["parameters"]
        assert result["metrics"] == first["metrics"]
        assert result["dataset_url"] == first["dataset_url"]
        assert {item["filename"] for item in result["downloads"]} >= {"after.hair", "target.json", "plan.json", "metrics.json"}
    finally:
        second.close()


def test_simulation_restart_keeps_workflow_and_both_clickable_candidates(backend):
    first = completed(backend, backend.simulate({"asset_id": "big_wavy1", "operation": "cut_plane", "cut_below_nose_mm": 100, "cut_slope": 0}))["result"]
    second = restart(backend)
    try:
        result = completed(second, second.load({"preset_id": first["preset_id"]}))["result"]
        assert result["workflow"] == first["workflow"]
        assert len(result["candidates"]) == 2
        assert result["workflow"]["selected_candidate"] == "c02"
        assert [item["metrics"]["target_status"] for item in result["candidates"]] == ["fail", "pass"]
        for candidate in result["candidates"]:
            clicked = completed(second, second.load({"preset_id": candidate["preset_id"]}))
            assert clicked["status"] == "completed", clicked
            assert clicked["result"]["metrics"] == candidate["metrics"]
            assert len(clicked["result"]["candidates"]) == 2
    finally:
        second.close()


def test_first_start_bootstraps_pre_registry_real_jobs(backend):
    custom = completed(backend, backend.cut({"asset_id": "big_wavy1"}))["result"]
    simulated = completed(backend, backend.simulate({"asset_id": "big_wavy1", "operation": "cut_plane", "cut_below_nose_mm": 100, "cut_slope": 0}))["result"]
    (backend.output / "presets.json").unlink()
    second = restart(backend)
    try:
        assert second.catalog()["rejected_presets"] == []
        assert second.preset(custom["preset_id"])["parameters"] == custom["parameters"]
        assert len(second.preset(simulated["preset_id"])["candidates"]) == 2
        assert len(json.loads((backend.output / "presets.json").read_text())["presets"]) == 3
    finally:
        second.close()


@pytest.mark.parametrize("damage", ["missing", "after", "target", "metrics", "plan", "registry_path", "registry_id", "registry_asset"])
def test_changed_or_missing_saved_preset_is_reported_and_not_restored(backend, damage):
    response = backend.cut({"asset_id": "big_wavy1"})
    first = completed(backend, response)["result"]
    folder = backend.output / "jobs" / response["job_id"]
    registry_path = backend.output / "presets.json"
    if damage == "missing":
        (folder / "cut/after.hair").unlink()
    elif damage == "after":
        with (folder / "cut/after.hair").open("ab") as stream:
            stream.write(b"tampered")
    elif damage == "target":
        path = folder / "target.json"
        value = json.loads(path.read_text())
        value["target"]["cut_below_nose_mm"] += 1
        save(path, value)
    elif damage in ("metrics", "plan"):
        path = folder / "cut" / f"{damage}.json"
        value = json.loads(path.read_text())
        if damage == "metrics":
            value["cut_strands"] = 900000
        else:
            value["operations"][0]["cut_slope"] = .9
        save(path, value)
    else:
        value = json.loads(registry_path.read_text())
        value["presets"][0][{"registry_path": "run_dir", "registry_id": "id", "registry_asset": "asset_id"}[damage]] = {
            "registry_path": "../private", "registry_id": "job_../../private_custom", "registry_asset": "../../private"}[damage]
        save(registry_path, value)
    second = restart(backend)
    try:
        assert first["preset_id"] not in {item["id"] for item in second.catalog()["presets"]}
        assert len(second.catalog()["rejected_presets"]) == 1
        with pytest.raises(ValueError, match="没有这个方案"):
            second.load({"preset_id": first["preset_id"]})
        assert second.preset("original")
    finally:
        second.close()


@pytest.mark.parametrize("contents", ['{broken JSON', '[]', '{"schema_version": 1, "presets": [null, {"id": []}]}'])
def test_corrupt_registry_does_not_crash_or_claim_saved_success(backend, contents):
    backend.output.mkdir(parents=True)
    (backend.output / "presets.json").write_text(contents)
    second = restart(backend)
    try:
        assert second.catalog()["rejected_presets"]
        assert [item["id"] for item in second.catalog()["presets"]] == ["original"]
        assert completed(second, second.load({"preset_id": "original"}))["status"] == "completed"
    finally:
        second.close()


def test_atomic_registry_failure_keeps_previous_file_and_reports_failed_job(backend, monkeypatch):
    first = completed(backend, backend.cut({"asset_id": "big_wavy1"}))["result"]
    registry = backend.output / "presets.json"
    before = registry.read_bytes()
    replace = Path.replace
    def fail_registry_replace(path, target):
        if Path(target) == registry:
            raise OSError("registry replacement failed")
        return replace(path, target)
    monkeypatch.setattr(Path, "replace", fail_registry_replace)
    response = backend.cut({"asset_id": "big_wavy1", "cut_below_nose_mm": 115})
    result = completed(backend, response)
    assert result["status"] == "failed"
    assert "registry replacement failed" in result["error"]
    assert registry.read_bytes() == before
    assert not list(backend.output.glob(".presets.*.tmp"))
    assert backend.preset(first["preset_id"])
    assert f"job_{response['job_id']}_custom" not in backend.presets


@pytest.mark.parametrize("candidate_format", ["list", "dict"])
def test_historical_workflow_normalizes_candidate_ids_and_links_exact_saved_presets(backend, candidate_format):
    folder = backend.root / "runs/history"
    candidates = [{"candidate_id": "c02", "parameters": {"cut_slope": .18}, "metrics": {"target_status": "pass"},
                   "after_hair": str(folder / "candidates/c02/after.hair")},
                  {"candidate_id": "c01", "parameters": {"cut_slope": .08}, "metrics": {"target_status": "fail"}}]
    summary = {"mode": "deterministic_search" if candidate_format == "list" else "scripted_agent_simulation",
               "model_calls": 0, "selected_candidate": "c02",
               "candidates": candidates if candidate_format == "list" else {item["candidate_id"]: item for item in candidates}}
    save(folder / "summary.json", summary)
    for key in ("c01", "c02"):
        backend.presets["history_" + key] = {"id": "history_" + key, "asset_id": "big_wavy1",
                                           "run_dir": str(folder / "candidates" / key), "after_path": str(folder / "candidates" / key / "after.hair")}
    result = backend._workflow(backend.preset("history_c02"))
    assert result["mode"] == summary["mode"]
    assert result["selected_candidate"] == "c02"
    assert [item["candidate_id"] for item in result["candidates"]] == ["c02", "c01"]
    assert [item["preset_id"] for item in result["candidates"]] == ["history_c02", "history_c01"]
    assert [item["metrics"]["target_status"] for item in result["candidates"]] == ["pass", "fail"]


@pytest.mark.parametrize("change", ["unknown_mode", "scalar_candidates", "scalar_candidate", "missing_id", "duplicate_id", "wrong_path", "unknown_selected"])
def test_unknown_historical_workflow_schema_reports_failure(backend, change):
    folder = backend.root / "runs/history"
    candidate = {"candidate_id": "c01", "parameters": {}, "metrics": {"target_status": "fail"}}
    value = {"mode": "deterministic_search", "selected_candidate": "c01", "candidates": [candidate]}
    if change == "unknown_mode":
        value["mode"] = "unrecognized"
    elif change == "scalar_candidates":
        value["candidates"] = "c01"
    elif change == "scalar_candidate":
        value["candidates"] = ["c01"]
    elif change == "missing_id":
        candidate.pop("candidate_id")
    elif change == "duplicate_id":
        value["candidates"].append(dict(candidate))
    elif change == "wrong_path":
        candidate["after_hair"] = str(folder / "candidates/c02/after.hair")
    else:
        value["selected_candidate"] = "c02"
    save(folder / "summary.json", value)
    preset = {"id": "history", "asset_id": "big_wavy1", "run_dir": str(folder / "candidates/c01"),
              "after_path": str(folder / "candidates/c01/after.hair")}
    after = Path(preset["after_path"])
    after.parent.mkdir(parents=True)
    after.write_bytes((backend.root / "assets/big_wavy1/source.hair").read_bytes())
    backend.presets["history"] = preset
    result = completed(backend, backend.load({"preset_id": "history"}))
    assert result["status"] == "failed"
    assert "历史流程" in result["error"]
    assert "result" not in result


def test_real_catalog_historical_workflows_cover_all_ten_saved_scenarios():
    # This repository integration check reads only small real report files. It
    # does not recompute geometry, export data, or alter historical runs.
    if not (demo.REPO_ROOT / "runs/bob_soft_001/summary.json").is_file():
        pytest.skip("downloaded local demonstration reports are unavailable")
    data = real_data.catalog()
    instance = demo.DemoBackend.__new__(demo.DemoBackend)
    instance.root = demo.REPO_ROOT
    instance.lock = threading.RLock()
    instance.presets = {item["id"]: item for item in data}
    assert len(data) == 10
    for preset in data:
        workflow = instance._workflow(preset)
        assert workflow["model_calls"] == 0
        assert workflow["api_called"] is False
        for candidate in workflow.get("candidates", []):
            if "preset_id" in candidate:
                linked = instance.preset(candidate["preset_id"])
                expected = instance.resolve(preset["run_dir"]).parent / candidate["candidate_id"] / "after.hair"
                assert instance.resolve(linked["after_path"]) == expected
        if preset["id"] in ("big_wavy_soft85", "short_curly_bob", "short_curly_protected"):
            assert workflow["mode"] == "deterministic_search"
            assert workflow["candidates"]


def test_registered_file_paths_cannot_escape(backend, tmp_path):
    with pytest.raises(ValueError):
        backend.register_file(tmp_path.parent / "unrelated.txt")
    with pytest.raises(ValueError):
        backend.load({"preset_id": "original", "after_path": "elsewhere"})
    with pytest.raises(ValueError):
        backend.blender({"preset_id": "original", "full": "yes"})
    with pytest.raises(ValueError):
        demo.DemoHTTPServer(("0.0.0.0", 0), backend)


@pytest.fixture
def http(backend):
    static = backend.root / "web" / "haircut-demo"
    static.mkdir(parents=True)
    (static / "index.html").write_text("<h1>Local demo</h1>")
    # Execute the real BaseHTTPRequestHandler against raw HTTP bytes. This is
    # independent of sandbox loopback-connect permissions and still exercises
    # parsing, headers, JSON, file dispatch, ranges, and response serialization.
    return SimpleNamespace(backend=backend, static_root=static, server_port=8765)


def request(server, path, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else b""
    merged = {"Host": f"127.0.0.1:{server.server_port}", "Content-Type": "application/json",
              "Content-Length": str(len(data)), **(headers or {})}
    raw = (f"{method} {path} HTTP/1.0\r\n" + "".join(f"{key}: {value}\r\n" for key, value in merged.items()) + "\r\n").encode() + data
    class Transport:
        def __init__(self):
            self.output = bytearray()
        def makefile(self, *args):
            return io.BytesIO(raw)
        def sendall(self, value):
            self.output.extend(value)
    transport = Transport()
    demo.DemoHandler(transport, ("127.0.0.1", 43210), server)
    head, payload = bytes(transport.output).split(b"\r\n\r\n", 1)
    status, fields = head.split(b"\r\n", 1)
    return int(status.split()[1]), dict(BytesHeaderParser().parsebytes(fields)), payload


def test_http_origin_host_and_request_validation(http):
    assert request(http, "/api/health")[0] == 200
    assert request(http, "/api/catalog", headers={"Host": "evil.example"})[0] == 403
    assert request(http, "/api/load", "POST", {"preset_id": "original"}, {"Origin": "https://evil.example"})[0] == 403
    assert request(http, "/api/load", "POST", {"preset_id": "original"}, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert request(http, "/api/cut", "POST", {"asset_id": "big_wavy1", "cut_slope": float("nan")})[0] == 400
    assert request(http, "/api/load", "POST", {"preset_id": "original"}, {"Content-Type": "text/plain"})[0] == 400
    assert request(http, "/api/nope", "POST", {})[0] == 404


@pytest.mark.parametrize("path", ["/../assets/big_wavy1/source.hair", "/%2e%2e/assets/big_wavy1/source.hair",
                                      "/..%5Cassets/big_wavy1/source.hair", "/files/../../assets/big_wavy1/source.hair",
                                      "/data/00000000000000000000000000000000/../../target.json", "/.git/config"])
def test_http_no_repo_traversal(http, path):
    assert request(http, path)[0] == 404


def test_http_registered_download_and_ranges(http, backend):
    result = completed(backend, backend.load({"preset_id": "original"}))["result"]
    descriptor = result["dataset_url"]
    assert request(http, descriptor)[0] == 200
    geometry = descriptor.replace("dataset.json", "geometry.bin")
    code, headers, body = request(http, geometry, headers={"Range": "bytes=2-5"})
    assert (code, body) == (206, b"2345")
    assert headers["Content-Range"] == "bytes 2-5/10"
    assert request(http, geometry, headers={"Range": "bytes=-3"})[2] == b"789"
    assert request(http, geometry, headers={"Range": "bytes=99-"})[0] == 416
    download = result["downloads"][0]
    code, headers, body = request(http, download["download_url"])
    assert code == 200 and body
    assert headers["Content-Disposition"].startswith("attachment;")
    assert request(http, download["url"], "HEAD")[2] == b""
    assert request(http, "/files/" + "0" * 32)[0] == 404
