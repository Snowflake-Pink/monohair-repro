#!/bin/bash
#SBATCH -J monohair-finish-CASE_NAME
#SBATCH --gres=gpu:1
#SCO --worker-spec=N6lS.Iu.I10.1.8c128g
#SCO --quota-type=spot
#SCO --container-image-url=registry.cn-sh-01.sensecore.cn/ccr-zhicheng-06/setup_env09151812:setup-20260915101301
# Second half of MonoHair for one case, after infer_inner.py's render + DeepMVSHair have run:
#   1. the fusion pass infer_inner.py shells out to:  python PMVO.py --PMVO.infer_inner --PMVO.optimize=
#   2. HairGrow.py
# Both stop at options.py's interactive "override? (y/n)" (the saved options.yaml differs), which the authors answer
# by hand; we answer "y" the same way through a pipe. Steps are skipped when their .ok_<step> sentinel exists.
mkdir -p /data/inbox
touch /data/inbox/.w && echo WRITABLE || echo READONLY
LOG=/data/inbox/monohair_finish_$(date +%m%d_%H%M%S).log
exec > >(tee -a $LOG) 2>&1
set -uo pipefail
CASE=CASE_NAME
DEBIAN_FRONTEND=noninteractive dpkg -i /data/envs/monohair-debs/*.deb > /dev/null 2>&1 || echo "WARN dpkg failed"
export PATH=/data/envs/monohair/bin:$PATH
export PYTHONUNBUFFERED=1
cd /data/src/MonoHair
hostname; nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
nvidia-smi --query-gpu=timestamp,utilization.gpu,memory.used --format=csv,noheader -l 20 > /data/inbox/monohair_gpu_finish_${CASE}_$(date +%m%d_%H%M%S).csv &
SMI=$!

out=data/$CASE/output/10-16
# the DeepMVSHair volume must come from this run, i.e. be newer than our exterior (refine/) result
if [ ! data/$CASE/ours/Voxel_hair/Occ3D.mat -nt $out/refine/Occ3D.mat ]; then
  echo "FAILED $CASE: ours/Voxel_hair/Occ3D.mat missing or older than refine/Occ3D.mat"; kill $SMI; exit 1
fi
for step in pmvo_infer HairGrow; do
  if [ -e $out/.ok_$step ]; then echo "SKIP $CASE $step (done)"; continue; fi
  t0=$(date +%s)
  if [ $step = pmvo_infer ]; then
    yes y | python PMVO.py --yaml=configs/reconstruct/$CASE --PMVO.infer_inner --PMVO.optimize=
  else
    yes y | python HairGrow.py --yaml=configs/reconstruct/$CASE
  fi
  rc=${PIPESTATUS[1]}
  echo "STEP case=$CASE step=$step rc=$rc sec=$(( $(date +%s) - t0 ))" | tee -a /data/inbox/monohair_steps.tsv
  [ $rc -eq 0 ] || { echo "FAILED $CASE $step"; break; }
  touch $out/.ok_$step
done
ls -la $out/full 2>/dev/null
kill $SMI 2>/dev/null
echo "ALL_DONE log=$LOG"
