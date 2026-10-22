#!/bin/bash
#SBATCH -J monohair-repro
#SBATCH --gres=gpu:1
#SCO --worker-spec=N6lS.Iu.I10.1.8c128g
#SCO --quota-type=spot
#SCO --container-image-url=registry.cn-sh-01.sensecore.cn/ccr-zhicheng-06/setup_env09151812:setup-20260915101301
# MonoHair (CVPR'24) reproduction on 1x H100: PMVO -> infer_inner -> HairGrow for each case, from the authors'
# prepared example data (Full/*.zip). Steps are skipped when their .ok_<step> sentinel exists (ACP may run a job twice).
mkdir -p /data/inbox
touch /data/inbox/.w && echo WRITABLE || echo READONLY
LOG=/data/inbox/monohair_acp_$(date +%m%d_%H%M%S).log
exec > >(tee -a $LOG) 2>&1
set -uo pipefail
CASES=${CASES:-"big_wavy1 short_curly1"}
NAME=10-16                      # output/<NAME> is what the repo's configs use; the authors' copy sits in output_authors/

DEBIAN_FRONTEND=noninteractive dpkg -i /data/envs/monohair-debs/*.deb > /dev/null 2>&1 || echo "WARN dpkg failed"
export PATH=/data/envs/monohair/bin:$PATH   # infer_inner.py shells out to `python PMVO.py`
export PYTHONUNBUFFERED=1
cd /data/src/MonoHair
hostname; nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
python -c 'import torch; print("torch", torch.__version__, torch.cuda.get_device_name(0))'

nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader -l 20 > /data/inbox/monohair_gpu_$(date +%m%d_%H%M%S).csv &
SMI=$!

for case in $CASES; do
  out=data/$case/output/$NAME
  mkdir -p $out
  # several copies of this job may run at once: each claims a case with an atomic mkdir and skips claimed ones
  if ! mkdir $out/.claim 2>/dev/null; then echo "SKIP $case (claimed by $(cat $out/.claim/host 2>/dev/null))"; continue; fi
  hostname > $out/.claim/host
  for step in PMVO infer_inner HairGrow; do
    if [ -e $out/.ok_$step ]; then echo "SKIP $case $step (done)"; continue; fi
    t0=$(date +%s)
    python $step.py --yaml=configs/reconstruct/$case
    rc=$?
    echo "STEP case=$case step=$step rc=$rc sec=$(( $(date +%s) - t0 ))" | tee -a /data/inbox/monohair_steps.tsv
    [ $rc -eq 0 ] || { echo "FAILED $case $step"; break; }
    touch $out/.ok_$step
  done
  ls -la $out/full 2>/dev/null | tail -n 20
done

kill $SMI 2>/dev/null
echo "ALL_DONE log=$LOG"
