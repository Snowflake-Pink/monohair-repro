"""Acceptance orchestration tests use a mocked planner and tiny JSON inputs."""
import copy
import csv
import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import haircut_acceptance as acceptance


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "examples").mkdir(parents=True)
    (root / "assets").mkdir()
    (root / "assets/asset.json").write_text('{"asset_id":"fixture"}', encoding="utf-8")
    for name in ("normal", "partial", "broken"):
        (root / f"examples/{name}.json").write_text(json.dumps({"id": name}), encoding="utf-8")
    monkeypatch.setattr(acceptance, "REPO_ROOT", root)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return root


def case(case_id="normal", *, expected=None, preview=True):
    return {"id": case_id, "asset_config": "assets/asset.json",
            "target": f"examples/{case_id}.json", "offsets_mm": [-25, 0, 25],
            "expected_status": expected or ["completed"], "preview": preview}


def manifest(repo, cases):
    path = repo / "manifest.json"
    path.write_text(json.dumps({"schema_version": "1.0", "cases": cases}), encoding="utf-8")
    return path


@pytest.fixture
def mock_planner(monkeypatch):
    calls = []
    results = {}

    def planner(config, target, out, *, offsets, preview):
        calls.append({"config": config, "target": target, "out": out,
                      "offsets": offsets, "preview": preview})
        name = Path(target).stem
        override = results.get(name)
        if isinstance(override, Exception):
            raise override
        out = Path(out)
        assert not out.exists(), "each planner must receive a new directory"
        candidate_dir = out / "candidates/c02"
        candidate_dir.mkdir(parents=True)
        after = candidate_dir / "after.hair"
        after.write_bytes(b"mock geometry output; no real assets used")
        partial = name == "partial"
        selected = {"candidate_id": "c02", "run_dir": str(candidate_dir), "after_hair": str(after),
                    "parameters": {"cut_below_nose_mm": 85}, "rank": [0, 0], "accepted": True,
                    "metrics": {"constraints_passed": True, "target_status": "partial" if partial else "pass",
                                "cut_strands": 3, "protected_strands": 2 if partial else 0,
                                "unreachable_strands": 0, "target_coverage": 1.0}}
        result = {"status": "partial" if partial else "completed", "mode": "deterministic_search",
                  "model_calls": 0, "selected_candidate": "c02", "selected_run_dir": str(candidate_dir),
                  "after_hair": str(after), "candidates": [selected]}
        if callable(override):
            override(result)
        (out / "summary.json").write_text(json.dumps(result), encoding="utf-8")
        (out / "instructions.md").write_text("# Mock instructions\n", encoding="utf-8")
        if preview:
            (out / "preview").mkdir()
            (out / "preview/comparison.png").write_bytes(b"mock preview")
        return copy.deepcopy(result)

    monkeypatch.setattr(acceptance, "plan_cut", planner)
    return calls, results


def test_expected_completed_and_partial_cases_both_pass(repo, mock_planner):
    source = manifest(repo, [case(), case("partial", expected=["partial"])])
    summary = acceptance.run_acceptance(source, "runs/acceptance", preview=True)
    assert summary["status"] == "ready"
    assert summary["accepted_count"] == 2
    assert summary["model_calls"] == 0
    assert [record["status"] for record in summary["cases"]] == ["completed", "partial"]
    assert summary["cases"][1]["metrics"]["protected_strands"] == 2
    assert all(record["elapsed_seconds"] >= 0 for record in summary["cases"])
    out = repo / "runs/acceptance"
    assert json.loads((out / "summary.json").read_text(encoding="utf-8")) == summary
    with (out / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]["status"] == "partial"
    assert rows[1]["protected_strands"] == "2"
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "预期 partial 的用例可以通过本验收" in report
    assert "partial" in report and "模型调用数：0" in report
    assert "cases/normal/candidates/c02/after.hair" in report
    assert "cases/normal/preview/comparison.png" in report


def test_exception_in_first_case_does_not_stop_second(repo, mock_planner):
    calls, results = mock_planner
    results["broken"] = RuntimeError("mock geometry failure")
    source = manifest(repo, [case("broken"), case()])
    summary = acceptance.run_acceptance(source, "runs/failure")
    assert summary["status"] == "blocked"
    assert len(calls) == 2
    assert summary["cases"][0]["accepted"] is False
    assert "mock geometry failure" in summary["cases"][0]["error"]
    assert summary["cases"][1]["accepted"] is True
    assert (repo / "runs/failure/cases/broken/acceptance.json").is_file()
    assert (repo / "runs/failure/report.md").is_file()


@pytest.mark.parametrize("bad_id", ["../escape", "a/b", "a\\b", ".", "..", "a b", "中文", "NUL"])
def test_unsafe_ids_rejected_before_output_creation(repo, mock_planner, bad_id):
    source = manifest(repo, [{**case(), "id": bad_id}])
    with pytest.raises(ValueError):
        acceptance.run_acceptance(source, "runs/rejected")
    assert not (repo / "runs/rejected").exists()
    assert not mock_planner[0]


@pytest.mark.parametrize("second_id", ["normal", "NORMAL"])
def test_duplicate_ids_rejected_before_output_creation(repo, mock_planner, second_id):
    source = manifest(repo, [case(), {**case(), "id": second_id}])
    with pytest.raises(ValueError, match="重复"):
        acceptance.run_acceptance(source, "runs/rejected")
    assert not (repo / "runs/rejected").exists()


def test_existing_output_never_overwritten(repo, mock_planner):
    source = manifest(repo, [case()])
    out = repo / "runs/existing"
    out.mkdir(parents=True)
    marker = out / "keep.txt"
    marker.write_text("preserve me", encoding="utf-8")
    with pytest.raises(FileExistsError):
        acceptance.run_acceptance(source, out)
    assert marker.read_text(encoding="utf-8") == "preserve me"
    assert not mock_planner[0]


def test_nonzero_model_calls_block_acceptance(repo, mock_planner):
    mock_planner[1]["normal"] = lambda result: result.update(model_calls=1)
    source = manifest(repo, [case()])
    summary = acceptance.run_acceptance(source, "runs/nonzero")
    assert summary["status"] == "blocked"
    assert summary["model_calls"] == 1
    assert "model_calls=0" in summary["cases"][0]["error"]


@pytest.mark.parametrize("change", [
    lambda result: result.update(selected_candidate="missing"),
    lambda result: result["candidates"][0]["metrics"].update(constraints_passed=False),
    lambda result: Path(result["after_hair"]).unlink(),
])
def test_invalid_selected_output_cannot_pass(repo, mock_planner, change):
    mock_planner[1]["normal"] = change
    source = manifest(repo, [case()])
    summary = acceptance.run_acceptance(source, "runs/invalid")
    assert summary["status"] == "blocked"
    assert summary["cases"][0]["accepted"] is False
    assert summary["cases"][0]["error"]


def test_partial_does_not_pass_when_completed_expected(repo, mock_planner):
    source = manifest(repo, [case("partial", expected=["completed"])])
    summary = acceptance.run_acceptance(source, "runs/unexpected_partial")
    assert summary["status"] == "blocked"
    assert "实际状态 partial" in summary["cases"][0]["error"]


@pytest.mark.parametrize("global_preview", [False, True])
def test_preview_requires_both_global_and_per_case_flags(repo, mock_planner, global_preview):
    source = manifest(repo, [case(preview=True), case("partial", expected=["partial"], preview=False)])
    acceptance.run_acceptance(source, "runs/preview", preview=global_preview)
    assert [call["preview"] for call in mock_planner[0]] == [global_preview, False]


def test_requested_preview_error_blocks_even_when_comparison_exists(repo, mock_planner):
    mock_planner[1]["normal"] = lambda result: result.update(preview_error="mock renderer failure")
    source = manifest(repo, [case(preview=True)])
    summary = acceptance.run_acceptance(source, "runs/preview_error", preview=True)
    assert (repo / "runs/preview_error/cases/normal/preview/comparison.png").is_file()
    assert summary["status"] == "blocked"
    assert "mock renderer failure" in summary["cases"][0]["error"]


def test_requested_preview_must_have_real_comparison_file(repo, mock_planner, monkeypatch):
    base_planner = acceptance.plan_cut

    def without_comparison(*args, **kwargs):
        result = base_planner(*args, **kwargs)
        (Path(args[2]) / "preview/comparison.png").unlink()
        return result

    monkeypatch.setattr(acceptance, "plan_cut", without_comparison)
    source = manifest(repo, [case(preview=True)])
    summary = acceptance.run_acceptance(source, "runs/missing_preview", preview=True)
    assert summary["status"] == "blocked"
    assert "preview/comparison.png 不存在" in summary["cases"][0]["error"]


def test_inputs_and_script_hashes_are_recorded(repo, mock_planner):
    (repo / "scripts").mkdir()
    script = repo / "scripts/haircut_planner.py"
    script.write_text("# frozen mock version\n", encoding="utf-8")
    source = manifest(repo, [case()])
    summary = acceptance.run_acceptance(source, "runs/hashes")
    assert summary["provenance"]["manifest_sha256"] == acceptance.sha256_file(source)
    assert summary["provenance"]["script_sha256"]["haircut_planner.py"] == acceptance.sha256_file(script)
    record = summary["cases"][0]
    assert record["inputs"]["asset_config"]["sha256"] == acceptance.sha256_file(repo / "assets/asset.json")
    assert record["inputs"] == record["inputs_after"]


def test_modified_target_cannot_be_frozen_as_baseline(repo, mock_planner):
    def mutate_target(result):
        (repo / "examples/normal.json").write_text('{"changed":true}', encoding="utf-8")

    mock_planner[1]["normal"] = mutate_target
    source = manifest(repo, [case()])
    summary = acceptance.run_acceptance(source, "runs/mutated")
    assert summary["status"] == "blocked"
    assert "运行期间输入配置或目标发生变化" in summary["cases"][0]["error"]


def test_missing_input_fails_case_but_keeps_remaining_cases(repo, mock_planner):
    source = manifest(repo, [{**case("broken"), "target": "examples/missing.json"}, case()])
    summary = acceptance.run_acceptance(source, "runs/missing_input")
    assert summary["status"] == "blocked"
    assert len(mock_planner[0]) == 1
    assert summary["cases"][1]["accepted"] is True


def test_relative_paths_and_cli_success_ignore_cwd(repo, mock_planner, tmp_path, monkeypatch, capsys):
    manifest(repo, [case()])
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert acceptance.main(["--manifest", "manifest.json", "--out", "runs/relative"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "ready"
    assert (repo / "runs/relative/summary.json").is_file()
    assert not (elsewhere / "runs").exists()
    assert mock_planner[0][0]["config"] == repo / "assets/asset.json"


def test_cli_returns_one_for_blocked_suite(repo, mock_planner, capsys):
    mock_planner[1]["normal"] = RuntimeError("failure")
    manifest(repo, [case()])
    assert acceptance.main(["--manifest", "manifest.json", "--out", "runs/blocked"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"


def test_main_configures_both_output_streams_as_utf8(repo, mock_planner, monkeypatch):
    class ConfigurableStream(io.StringIO):
        def reconfigure(self, **kwargs):
            self.config = kwargs

    stdout, stderr = ConfigurableStream(), ConfigurableStream()
    monkeypatch.setattr(acceptance.sys, "stdout", stdout)
    monkeypatch.setattr(acceptance.sys, "stderr", stderr)
    manifest(repo, [case()])
    assert acceptance.main(["--manifest", "manifest.json", "--out", "runs/utf8"]) == 0
    assert stdout.config["encoding"] == stderr.config["encoding"] == "utf-8"
    assert json.loads(stdout.getvalue())["status"] == "ready"
