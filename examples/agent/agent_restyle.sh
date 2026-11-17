#!/bin/bash
# A whole restyle (cuts, perm, styling, dry trims) planned step by step by a model through Claude Code (claude -p).
#   bash examples/agent/agent_restyle.sh <slurm job id or ""> <model> <mode: restyle | restyle_judge> <runs> [budget USD] \
#       [trim cap mm, 0 = none] [tag]
# Runs land in runs/agent/<model>_<mode><tag>_<k>. Needs runs/agent/restyle_prep (python -m hair_ops.agent.restyle_env
# prepare ...). claude is started the way ~/.bashrc does it: through the `clagent` hard link (processes named `claude`
# get killed on this login node), with only the HTTP proxy on 17895 and temp files under ~/opd_home/tmp. The tool
# server gets software EGL so that `render` works on a CPU node.
set -u
cd "$(dirname "$0")/../.."
JOB=${1-}; MODEL=${2-haiku}; MODE=${3-restyle}; RUNS=${4-3}; BUDGET=${5-5}; CAP=${6-0}; TAG=${7-}
EGL="env __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json CUDA_VISIBLE_DEVICES= LP_NUM_THREADS=4"
PREFIX="$EGL"
if [ -n "$JOB" ] && [ -n "$(squeue -h -j "$JOB" -t R 2>/dev/null)" ]; then
  PREFIX="srun --jobid=$JOB --overlap -N1 -n1 -c4 --gres=gpu:0 $EGL"
fi
native=$(readlink -f "$(type -P claude)")
CLAUDE_BIN="$(dirname "$native")/clagent"
[ "$native" -ef "$CLAUDE_BIN" ] || ln -f -- "$native" "$CLAUDE_BIN"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export HTTP_PROXY=http://127.0.0.1:17895 HTTPS_PROXY=http://127.0.0.1:17895 http_proxy=http://127.0.0.1:17895 \
       https_proxy=http://127.0.0.1:17895 ALL_PROXY= CLAUDE_CODE_TMPDIR="$HOME/opd_home/tmp" TMPDIR="$HOME/opd_home/tmp"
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
