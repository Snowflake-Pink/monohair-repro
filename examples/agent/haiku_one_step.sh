#!/bin/bash
# One haircut step planned by Haiku through Claude Code (claude -p), three runs without the solver and one with it,
# then scored against the solver's best single step and the demo's first step.
# Settings come from the environment, or from examples/agent/local.env (not tracked) if it exists:
#   CLAUDE_BIN     the Claude Code executable (default: claude)
#   CLAUDE_PROXY   an HTTP proxy for it (default: none)
#   CLAUDE_TMPDIR  its temp directory (default: unchanged)
#   bash examples/agent/haiku_one_step.sh [slurm job id for the tool server; empty = run it here]
set -u
cd "$(dirname "$0")/../.."      # the repository root
JOB=${1-}
PREFIX=""
if [ -n "$JOB" ] && [ -n "$(squeue -h -j "$JOB" -t R 2>/dev/null)" ]; then
  PREFIX="srun --jobid=$JOB --overlap -N1 -n1 -c4 --gres=gpu:0"
fi
echo "tool server: ${PREFIX:-login node}"
[ -f examples/agent/local.env ] && . examples/agent/local.env
CLAUDE_BIN=${CLAUDE_BIN:-claude}
if [ -n "${CLAUDE_PROXY:-}" ]; then
  unset ALL_PROXY all_proxy
  export HTTP_PROXY=$CLAUDE_PROXY HTTPS_PROXY=$CLAUDE_PROXY http_proxy=$CLAUDE_PROXY https_proxy=$CLAUDE_PROXY
fi
if [ -n "${CLAUDE_TMPDIR:-}" ]; then
  mkdir -p "$CLAUDE_TMPDIR"
  export CLAUDE_CODE_TMPDIR=$CLAUDE_TMPDIR TMPDIR=$CLAUDE_TMPDIR
fi
if [ ! -f runs/agent/salon_target.npz ]; then        # the demo's length map + 30 mm, as its salon cuts aimed at
  mkdir -p runs/agent
  OPENBLAS_NUM_THREADS=1 .venv/bin/python - <<'PY'
import numpy as np
from hair_ops.model import load_asset
state = load_asset("assets/me_big_wavy1/asset.json", ".")
goal = np.load("runs/restyle/me_to_short_curly1/length_goal.npz")
keep = np.minimum(state.lengths()[goal["strand_ids"]], goal["keep_length_m"] + .030)
np.savez("runs/agent/salon_target.npz", strand_ids=goal["strand_ids"], keep_length_m=keep)
PY
fi
R="这是剪烫流程的第一步：用一步剪发操作尽量接近目标长度。目标已经比最终发型多留了 30 mm，留给烫发后的干剪修形。"
for run in design_1 design_2 design_3 solver_1; do
  out=runs/agent/haiku_$run
  if [ -f "$out/run.json" ] && grep -q '"status": "finalized"' "$out/run.json"; then echo "$run: done before"; continue; fi
  rm -rf "$out"
  OPENBLAS_NUM_THREADS=1 .venv/bin/python -m hair_ops.agent.claude_code --asset-config assets/me_big_wavy1/asset.json \
    --target runs/agent/salon_target.npz --out "$out" --model haiku --mode "${run%_*}" --max-plan-steps 1 --request "$R" \
    --server-prefix "$PREFIX" --claude "$CLAUDE_BIN" --max-budget-usd 3 > "$out.log" 2>&1 &
  sleep 2
done
wait
for run in design_1 design_2 design_3 solver_1; do
  out=runs/agent/haiku_$run
  echo "$run: $(grep -E '"(exit_code|status|num_turns|cost_usd)"' "$out.log" | tr -d ' \n')"
done
