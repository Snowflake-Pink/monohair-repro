"""One record per agent run of the restyle environment, for the paper's figure 5 and table 4.

    python docs/paper/collect_runs.py            # reads runs/agent/*_restyle*_<k>, writes docs/paper/runs.json

The three uncapped Haiku runs of the first round are listed by hand: their directories were reused by later runs,
and the numbers are the ones recorded in docs/planner/自动规划与Agent操作环境.md at the time.
"""
import collections
import glob
import json
from pathlib import Path

ROUND_1 = ((.867, 17.3, 10.9, 2, .008, 167, 14), (.864, 17.1, 10.8, 2, .007, 196, 14), (.849, 16.6, 8.7, 3, .009, 203, 16))


def main():
    runs = []
    for run in sorted(glob.glob("runs/agent/*_restyle*_[0-9]")):
        run = Path(run)
        record = json.load(open(run / "run.json"))
        session = record.get("session") or {}
        if session.get("status") != "finalized":
            continue
        calls, undo, last = collections.Counter(), 0, None
        for line in open(run / "session" / "trace.jsonl"):
            event = json.loads(line)
            if event["event"] == "tool_call":
                last = event["name"]
                calls[last] += 1
            elif event["event"] == "tool_result" and last == "undo" and event["result"].get("ok"):
                undo += 1
        plan = session.get("plan") or []
        perm = [step["what"] for step in plan if step["kind"] == "烫发"]
        runs.append({"dir": run.name, "model": run.name.split("_")[0], "judge": "judge" in run.name, "cap": "nocap" not in run.name,
                     "iou": session["final"]["iou_mean"], "hem": session["final"]["hemline_error_mm"], "wid": session["final"]["width_error_mm"],
                     "cuts": sum(1 for step in plan if step["kind"] == "剪发"), "permed": bool(perm) and perm[0] != "不烫",
                     "trims": sum(1 for step in plan if step["kind"] == "干剪修形"), "undo": undo, "evaluate": calls["evaluate"],
                     "render": calls["render"], "turns": record["num_turns"], "cost": round(record["cost_usd"], 3),
                     "min": round(record["wall_seconds"] / 60, 1), "tool_calls": session["tool_calls"]})
    for iou, hem, wid, cuts, cost, seconds, turns in ROUND_1:
        runs.append({"dir": "round1", "model": "haiku", "judge": False, "cap": False, "iou": iou, "hem": hem, "wid": wid, "cuts": cuts,
                     "permed": True, "trims": 1, "undo": 0, "evaluate": 2, "render": 0, "turns": turns, "cost": cost,
                     "min": round(seconds / 60, 1), "tool_calls": None})
    out = Path(__file__).parent / "runs.json"
    json.dump(runs, open(out, "w"), ensure_ascii=False, indent=1)
    print(len(runs), "runs ->", out)


if __name__ == "__main__":
    main()
