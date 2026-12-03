"""Offline readiness contracts use tiny assets, never the downloaded hair file."""
import builtins
import io
import json
from pathlib import Path
import shutil
import socket
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import haircut_preflight as preflight


@pytest.fixture
def local_repo(tmp_path, monkeypatch):
    source_root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "examples").mkdir()
    asset_dir = repo / "assets" / "big_wavy1"
    asset_dir.mkdir(parents=True)
    for filename in preflight.CORE_SCRIPTS:
        shutil.copyfile(source_root / "scripts" / filename, repo / "scripts" / filename)
    shutil.copyfile(source_root / preflight.EXAMPLE_TARGET, repo / preflight.EXAMPLE_TARGET)
    # One root-to-tip, two-point strand; no real asset is read in this test suite.
    (asset_dir / "sample.hair").write_bytes(
        struct.pack("<IIH6f", 1, 2, 2, 0, 1, 0, 0, 0, 0))
    (asset_dir / "bust.obj").write_text(
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    config = {
        "asset_id": "big_wavy1", "input_units": "m",
        "input_coordinate_system": "monohair_y_up",
        "hair_path": "assets/big_wavy1/sample.hair",
        "bust_path": "assets/big_wavy1/bust.obj",
    }
    (asset_dir / "asset.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(preflight, "REPO_ROOT", repo)
    monkeypatch.setattr(preflight.shutil, "which", lambda name: None)
    return repo


def failed(report, name):
    return next(item for item in report["checks"] if item["name"] == name and item["status"] == "blocked")


def update_config(repo, **changes):
    path = repo / preflight.DEFAULT_ASSET_CONFIG
    config = json.loads(path.read_text(encoding="utf-8"))
    config.update(changes)
    path.write_text(json.dumps(config), encoding="utf-8")


def test_ready_without_api_key_openai_or_network(local_repo, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    original_import = builtins.__import__

    def no_openai(name, *args, **kwargs):
        assert name.split(".")[0] != "openai", "preflight must not import the OpenAI client"
        return original_import(name, *args, **kwargs)

    def no_network(*args, **kwargs):
        raise AssertionError("preflight must not connect to a network")

    monkeypatch.setattr(builtins, "__import__", no_openai)
    monkeypatch.setattr(socket, "create_connection", no_network)
    report = preflight.run_preflight()
    assert report["status"] == "ready"
    assert report["blocking_count"] == 0
    assert report["model_calls"] == 0
    blender = next(item for item in report["checks"] if item["name"] == "blender")
    assert blender["status"] == "optional"
    assert report["environment"]["blender_on_path"] is None
    assert "不等于剪发验收通过" in report["limitation"]


@pytest.mark.parametrize("field,value", [
    ("input_units", "mm"), ("input_units", None),
    ("input_coordinate_system", "blender_z_up"),
    ("input_coordinate_system", None),
    ("working_coordinate_system", "unknown"),
    ("point_order", "tip_to_root"),
    ("hair_path", ""), ("bust_path", None),
])
def test_unconfirmed_or_unsupported_asset_contract_is_blocked(local_repo, field, value):
    update_config(local_repo, **{field: value})
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    assert field in failed(report, "asset[1].config")["detail"]


@pytest.mark.parametrize("filename,check_name", [
    ("assets/big_wavy1/sample.hair", "asset[1].hair"),
    ("assets/big_wavy1/bust.obj", "asset[1].bust"),
    ("assets/big_wavy1/asset.json", "asset[1].config"),
])
def test_missing_asset_is_blocked(local_repo, filename, check_name):
    (local_repo / filename).unlink()
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, check_name)


@pytest.mark.parametrize("data", [
    b"short",  # Truncated header.
    struct.pack("<IIH", 1, 2, 2),  # Missing coordinate block.
    struct.pack("<IIH6f", 1, 2, 1, 0, 1, 0, 0, 0, 0),  # Count sum mismatch.
    struct.pack("<IIH3f", 1, 1, 1, 0, 1, 0),  # No usable curves.
    struct.pack("<II", 0xFFFFFFFF, 0xFFFFFFFF),  # Huge header must not allocate huge arrays.
])
def test_corrupt_hair_is_blocked(local_repo, data):
    (local_repo / "assets/big_wavy1/sample.hair").write_bytes(data)
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, "asset[1].hair")


@pytest.mark.parametrize("obj", [
    "v 0 0 0\n",  # No faces.
    "v nan 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
    "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n",
])
def test_corrupt_bust_is_blocked(local_repo, obj):
    (local_repo / "assets/big_wavy1/bust.obj").write_text(obj, encoding="utf-8")
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, "asset[1].bust")


def test_declared_scalp_is_checked_and_missing_scalp_is_blocked(local_repo):
    update_config(local_repo, scalp_path="assets/big_wavy1/missing_scalp.obj")
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, "asset[1].scalp")


def test_repo_relative_config_and_output_ignore_working_directory(local_repo, tmp_path, monkeypatch, capsys):
    unrelated = tmp_path / "elsewhere"
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    assert preflight.main(["--asset-config", preflight.DEFAULT_ASSET_CONFIG,
                           "--out", "results/preflight.json"]) == 0
    report = json.loads(capsys.readouterr().out)
    saved = json.loads((local_repo / "results/preflight.json").read_text(encoding="utf-8"))
    assert saved == report
    assert report["environment"]["asset_configs"] == [str((local_repo / preflight.DEFAULT_ASSET_CONFIG).resolve())]
    assert not (unrelated / "results").exists()


def test_repeated_and_absolute_asset_config_paths(local_repo, capsys):
    absolute = str(local_repo / preflight.DEFAULT_ASSET_CONFIG)
    assert preflight.main(["--asset-config", preflight.DEFAULT_ASSET_CONFIG,
                           "--asset-config", absolute]) == 0
    report = json.loads(capsys.readouterr().out)
    assert len(report["environment"]["asset_configs"]) == 2
    assert any(item["name"] == "asset[2].hair" and item["status"] == "pass"
               for item in report["checks"])


def test_hair_quick_check_never_reads_point_block(local_repo, monkeypatch):
    path = local_repo / "assets/big_wavy1/sample.hair"
    real_open = Path.open
    bytes_read = []

    class CountsOnly:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def read(self, size=-1):
            assert size >= 0 and self.stream.tell() + size <= 10
            data = self.stream.read(size)
            bytes_read.append(len(data))
            return data

    def counts_only(self, *args, **kwargs):
        stream = real_open(self, *args, **kwargs)
        return CountsOnly(stream) if self == path else stream

    monkeypatch.setattr(Path, "open", counts_only)
    detail = preflight._hair_structure(path)
    assert bytes_read == [8, 2]
    assert "未读取点坐标" in detail


def test_broken_core_script_syntax_is_blocked(local_repo):
    (local_repo / "scripts/haircut_agent.py").write_text("def broken(\n", encoding="utf-8")
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, "script.haircut_agent.py")


def test_missing_dependency_is_blocked_without_crashing(local_repo, monkeypatch):
    real_import = preflight.importlib.import_module

    def without_scipy(name):
        if name == "scipy":
            raise ImportError("test environment lacks scipy")
        return real_import(name)

    monkeypatch.setattr(preflight.importlib, "import_module", without_scipy)
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, "dependency.scipy")


def test_example_is_validated_by_core_operation(local_repo):
    path = local_repo / preflight.EXAMPLE_TARGET
    target = json.loads(path.read_text(encoding="utf-8"))
    target["target"]["cut_below_nose_mm"] = 301
    path.write_text(json.dumps(target), encoding="utf-8")
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    assert "cut_below_nose_mm" in failed(report, "example_target")["detail"]


@pytest.mark.parametrize("field", ["constraints", "target", "top_level"])
def test_example_rejects_unknown_fields_via_shared_target_validator(local_repo, field):
    path = local_repo / preflight.EXAMPLE_TARGET
    target = json.loads(path.read_text(encoding="utf-8"))
    if field == "top_level":
        target["unsupported_style"] = "layers"
    else:
        target[field]["unsupported_requirement"] = True
    path.write_text(json.dumps(target), encoding="utf-8")
    report = preflight.run_preflight()
    assert report["status"] == "blocked"
    failed(report, "example_target")


def test_main_configures_both_output_streams_as_utf8(local_repo, monkeypatch):
    class ConfigurableStream(io.StringIO):
        def reconfigure(self, **kwargs):
            self.config = kwargs

    stdout, stderr = ConfigurableStream(), ConfigurableStream()
    monkeypatch.setattr(preflight.sys, "stdout", stdout)
    monkeypatch.setattr(preflight.sys, "stderr", stderr)
    assert preflight.main([]) == 0
    assert stdout.config["encoding"] == stderr.config["encoding"] == "utf-8"
    assert json.loads(stdout.getvalue())["status"] == "ready"


def test_output_cannot_overwrite_input(local_repo, capsys):
    path = local_repo / preflight.DEFAULT_ASSET_CONFIG
    before = path.read_bytes()
    assert preflight.main(["--out", preflight.DEFAULT_ASSET_CONFIG]) == 1
    report = json.loads(capsys.readouterr().out)
    assert "不能覆盖" in failed(report, "output")["detail"]
    assert path.read_bytes() == before


def test_blocked_report_is_saved_and_cli_returns_one(local_repo, capsys):
    (local_repo / "assets/big_wavy1/sample.hair").unlink()
    output = local_repo / "preflight_failed.json"
    assert preflight.main(["--out", str(output)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "blocked"
    assert report["blocking_count"] >= 1
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "blocked"
