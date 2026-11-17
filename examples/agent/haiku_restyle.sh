#!/bin/bash
# A whole restyle (cuts, perm, styling, dry trims) planned step by step by Haiku through Claude Code (claude -p).
#   bash examples/agent/haiku_restyle.sh [slurm job id for the tool server] [runs]
# Needs runs/agent/restyle_prep (python -m hair_ops.agent.restyle_env prepare ...). claude is started the way
# ~/.bashrc does it: through the `clagent` hard link (processes named `claude` get killed on this login node), with
# only the HTTP proxy on 17895 and temp files under ~/opd_home/tmp.
set -u
cd "$(dirname "$0")/../.."
JOB=${1-}
RUNS=${2-3}
PREFIX=""
if [ -n "$JOB" ] && [ -n "$(squeue -h -j "$JOB" -t R 2>/dev/null)" ]; then
  PREFIX="srun --jobid=$JOB --overlap -N1 -n1 -c4 --gres=gpu:0"
fi
native=$(readlink -f "$(type -P claude)")
CLAUDE_BIN="$(dirname "$native")/clagent"
[ "$native" -ef "$CLAUDE_BIN" ] || ln -f -- "$native" "$CLAUDE_BIN"
unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy
export HTTP_PROXY=http://127.0.0.1:17895 HTTPS_PROXY=http://127.0.0.1:17895 http_proxy=http://127.0.0.1:17895 \
       https_proxy=http://127.0.0.1:17895 ALL_PROXY= CLAUDE_CODE_TMPDIR="$HOME/opd_home/tmp" TMPDIR="$HOME/opd_home/tmp"
R="把现在的长卷发通过剪发、烫发、定型和干剪修形，变得尽量接近目标短卷发。"
for k in $(seq 1 "$RUNS"); do
  out=runs/agent/haiku_restyle_$k
  rm -rf "$out"
  OPENBLAS_NUM_THREADS=1 .venv/bin/python -m hair_ops.agent.claude_code --prepared runs/agent/restyle_prep --mode restyle \
    --out "$out" --model haiku --request "$R" --server-prefix "$PREFIX" --claude "$CLAUDE_BIN" --timeout 3600 \
    --max-budget-usd 5 > "$out.log" 2>&1 &
  sleep 3
done
wait
for k in $(seq 1 "$RUNS"); do
  echo "run $k: $(tail -c 700 runs/agent/haiku_restyle_$k.log | tr -d '\n' | tr -s ' ')"
done
