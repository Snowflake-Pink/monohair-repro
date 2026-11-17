#!/bin/bash
# A whole restyle (cuts, perm, styling, dry trims) planned step by step by a model through Claude Code (claude -p).
#   bash examples/agent/agent_restyle.sh <slurm job id or ""> <model> <mode: restyle | restyle_judge> <runs> [budget USD] \
#       [trim cap mm, 0 = none] [tag]
# Runs land in runs/agent/<model>_<mode><tag>_<k>. Needs runs/agent/restyle_prep (python -m hair_ops.agent.restyle_env
# prepare ...). The tool server gets software EGL so that `render` works on a CPU node.
# Settings come from the environment, or from examples/agent/local.env (not tracked) if it exists:
#   CLAUDE_BIN     the Claude Code executable (default: claude)
#   CLAUDE_PROXY   an HTTP proxy for it (default: none)
#   CLAUDE_TMPDIR  its temp directory (default: unchanged)
set -u
cd "$(dirname "$0")/../.."
JOB=${1-}; MODEL=${2-haiku}; MODE=${3-restyle}; RUNS=${4-3}; BUDGET=${5-5}; CAP=${6-0}; TAG=${7-}
EGL="env __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json CUDA_VISIBLE_DEVICES= LP_NUM_THREADS=4"
PREFIX="$EGL"
if [ -n "$JOB" ] && [ -n "$(squeue -h -j "$JOB" -t R 2>/dev/null)" ]; then
  PREFIX="srun --jobid=$JOB --overlap -N1 -n1 -c4 --gres=gpu:0 $EGL"
fi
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
R="把现在的长卷发通过剪发、烫发、定型和干剪修形，变得尽量接近目标短卷发。"
for k in $(seq 1 "$RUNS"); do
  out=runs/agent/${MODEL}_${MODE}${TAG}_$k
  rm -rf "$out"
  OPENBLAS_NUM_THREADS=1 .venv/bin/python -m hair_ops.agent.claude_code --prepared runs/agent/restyle_prep --mode "$MODE" \
    --out "$out" --model "$MODEL" --request "$R" --server-prefix "$PREFIX" --claude "$CLAUDE_BIN" --timeout 3600 \
    --max-budget-usd "$BUDGET" --trim-cap-mm "$CAP" > "$out.log" 2>&1 &
  sleep 3
done
wait
for k in $(seq 1 "$RUNS"); do
  echo "$MODEL $MODE$TAG $k: $(grep -o '"final": {[^}]*' runs/agent/${MODEL}_${MODE}${TAG}_$k.log | head -1)"
done
