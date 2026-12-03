"""Offline contract regressions at the model-to-geometry boundary.

Fixtures are deliberately tiny and never load or alter downloaded assets.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from haircut_agent import AgentSession
import haircut_tool as core


def save(path: Path, value) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def contract_case(tmp_path):
    hair = tmp_path / "source.hair"
    core.write_hair(hair, np.array([[0, 1, 0], [0, .5, 0], [0, -1, 0]]),
                    np.array([0, 3]))
    bust = tmp_path / "bust.obj"
    bust.write_text("v 0 0 0\nv 0 1 1\nv 1 1 0\nf 1 2 3\n", encoding="utf-8")
    config = tmp_path / "asset.json"
    save(config, {"schema_version": "1.0", "asset_id": "contract_asset",
                  "input_units": "m", "input_coordinate_system": "monohair_y_up",
                  "hair_path": str(hair), "bust_path": str(bust)})
    target = {"schema_version": "1.0", "asset_id": "contract_asset", "template": "bob_plane",
              "target": {"cut_below_nose_mm": 100, "cut_slope": 0},
              "constraints": {"min_keep_length_mm": 20, "preserve_roots": True,
                              "allow_length_increase": False}}
    target_path = tmp_path / "target_source.json"
    save(target_path, target)
    params = {"cut_below_nose_mm": 100, "cut_slope": 0, "min_keep_length_mm": 20}
    plan = {"schema_version": "1.0", "asset_id": "contract_asset",
            "source_target": str(target_path),
            "operations": [{"op": "cut_plane", "region": "all", **params}]}
    return {"root": tmp_path, "config": config, "hair": hair, "bust": bust,
            "target": target, "target_path": target_path, "plan": plan, "params": params}


def make_session(case):
    return AgentSession(mode="rules", asset_config=case["config"],
                        target_path=case["target_path"], request="按固定目标剪发",
                        out_dir=case["root"] / "session", core=core)


@pytest.mark.parametrize("location,field,value", [
    (None, "protect_bangs", True),
    ("target", "region", "bangs"),
    ("constraints", "protect_bangs", True),
    (None, "schema_version", "2.0"),
])
def test_agent_rejects_unimplemented_target_semantics(contract_case, location, field, value):
    """A confirmed target must not silently lose an unsupported requirement."""
    case = contract_case
    target = copy.deepcopy(case["target"])
    destination = target if location is None else target[location]
    destination[field] = value
    save(case["target_path"], target)
    source_before = case["hair"].read_bytes()

    session = make_session(case)
    result = session.run()

    assert result["status"] == "failed"
    assert result["selected_candidate"] is None
    assert result["candidates"] == {}
    assert result["api_called"] is False
    assert case["hair"].read_bytes() == source_before
    assert not list(session.out_dir.rglob("after.hair"))


@pytest.mark.parametrize("change", ["protection_downgrade", "different_asset", "unknown_constraint"])
def test_apply_bound_plan_checks_fixed_target_before_writing(contract_case, change):
    """The public CLI/tool must enforce the same target boundary as the Agent."""
    case = contract_case
    target = copy.deepcopy(case["target"])
    plan = copy.deepcopy(case["plan"])
    if change == "protection_downgrade":
        target["constraints"]["min_keep_length_mm"] = 150
        plan["operations"][0]["min_keep_length_mm"] = 1
    elif change == "different_asset":
        target["asset_id"] = "another_asset"
    else:
        target["constraints"]["protect_bangs"] = True
    save(case["target_path"], target)
    source_before = {key: case[key].read_bytes() for key in ("hair", "bust", "target_path")}
    output = case["root"] / "candidate"

    with pytest.raises(ValueError):
        core.apply_plan(case["config"], plan, output)

    assert not (output / "after.hair").exists()
    for key, content in source_before.items():
        assert case[key].read_bytes() == content


def test_failed_reevaluation_clears_cached_success(contract_case):
    """A red check must not leave an older green result in session.json."""
    case = contract_case
    session = make_session(case)
    session.initialize()
    assert session.execute_tool("inspect_asset", {})["ok"]
    generated = session.execute_tool("apply_cut", case["params"])
    assert generated["ok"]
    args = {"candidate_id": "c01"}
    assert session.execute_tool("evaluate_cut", args)["ok"]
    after = Path(generated["after_hair"])
    after.write_bytes(b"changed after successful evaluation")

    result = session.execute_tool("evaluate_cut", args)

    assert result["ok"] is False
    candidate = session.state["candidates"]["c01"]
    assert candidate["status"] == "evaluation_failed"
    assert "metrics" not in candidate
    persisted = json.loads((session.out_dir / "session.json").read_text(encoding="utf-8"))
    assert persisted["candidates"]["c01"]["status"] == "evaluation_failed"
    assert "metrics" not in persisted["candidates"]["c01"]
    assert persisted["selected_candidate"] is None


def test_evaluator_rejects_cut_at_later_crossing_of_same_plane(contract_case):
    """Matching tip height does not prove the declared first-crossing operation."""
    case = contract_case
    core.write_hair(case["hair"], np.array([[0, 1, 0], [0, .8, 0],
                                           [0, 1.1, 0], [0, .8, 0]]),
                    np.array([0, 4]))
    output = case["root"] / "candidate"
    core.apply_plan(case["config"], case["plan"], output)
    # Simulate a faulty writer cutting the LAST crossing, then honestly hashing
    # that output. This has exact roots, no growth, and an on-plane endpoint.
    # Independent geometry validation must still catch the wrong operation.
    after_path = output / "after.hair"
    core.write_hair(after_path, np.array([[0, 1, 0], [0, .8, 0],
                                         [0, 1.1, 0], [0, .9, 0]]),
                    np.array([0, 4]))
    meta_path = output / "run_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["after_sha256"] = core.sha256_file(after_path)
    save(meta_path, meta)

    metrics = core.evaluate_run(case["config"], output, case["target_path"])

    assert metrics["constraints_passed"] is False
    assert metrics["target_status"] == "fail"
