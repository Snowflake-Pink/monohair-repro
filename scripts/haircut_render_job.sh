#!/bin/bash
#SBATCH -J haircut-render-RANGE_TAG
#SBATCH --gres=gpu:1
#SCO --worker-spec=N6lS.Iu.I10.1.8c128g
#SCO --quota-type=spot
#SCO --container-image-url=registry.cn-sh-01.sensecore.cn/ccr-zhicheng-06/setup_env09151812:setup-20260915101301
# Render frames FRAMES of the simulated-haircut demo with Blender 5.2.2 / Cycles on one H100.
# Frames already on AFS are skipped, so a preempted spot job can simply be resubmitted.
mkdir -p /data/inbox
touch /data/inbox/.w && echo WRITABLE || echo READONLY
LOG=/data/inbox/haircut_render_RANGE_TAG_$(date +%m%d_%H%M%S).log
exec > >(tee -a $LOG) 2>&1
set -uo pipefail
DEBIAN_FRONTEND=noninteractive dpkg -i /data/envs/monohair-debs/*.deb > /dev/null 2>&1 || echo "WARN dpkg mesa"   # libGL, libXfixes, ...
cd /data/envs/blender-debs
DEBIAN_FRONTEND=noninteractive dpkg -i x11-common_*.deb xkb-data_*.deb libxkbcommon0_*.deb libxrender1_*.deb \
  libxi6_*.deb libice6_*.deb libsm6_*.deb > /dev/null 2>&1 || echo "WARN dpkg"
mkdir -p /tmp/blender && tar -xJf /data/tools/blender/blender-5.2.2-linux-x64.tar.xz -C /tmp/blender --strip-components=1
if ldd /tmp/blender/blender | grep "not found"; then echo "MISSING LIBS"; exit 1; fi
hostname; nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
cd /tmp
/tmp/blender/blender -b --factory-startup --python /data/src/monohair_scripts/haircut_render.py -- \
  --data /data/datasets/monohair/haircut/big_wavy1_haircut.npz --out /data/datasets/monohair/haircut/final \
  --frames FRAMES --samples 512 2>&1 | grep -E "FRAME_DONE|RENDER_DONE|Error|rror|Traceback"
echo "ALL_DONE log=$LOG"
