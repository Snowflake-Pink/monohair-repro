#!/usr/bin/env bash
# Build the MonoHair runtime on AFS: venv /data/envs/monohair (py3.10, torch 2.4.1 cu121 -> runs on H100 sm_90),
# Mesa EGL debs for moderngl headless rendering cached in /data/envs/monohair-debs, code in /data/src/MonoHair.
set -euxo pipefail
ENV=/data/envs/monohair
IDX=https://mirrors.cloud.tencent.com/pypi/simple
unset PIP_CONSTRAINT || true
export UV_CACHE_DIR=/data/cache/uv-monohair UV_LINK_MODE=copy UV_HTTP_TIMEOUT=600

# code
git config --global --add safe.directory '*'
if [ ! -d /data/src/MonoHair/.git ]; then
  git clone -q https://gh-proxy.com/https://github.com/KeyuWu-CS/MonoHair /data/src/MonoHair
fi
git -C /data/src/MonoHair checkout -q 38c3bce7e881e13929656fc9b5038e119380d393
git -C /data/src/MonoHair log --oneline -1

# system libs (Mesa software EGL/GL); keep the .debs so ACP jobs can dpkg -i offline
if ! ls /data/envs/monohair-debs/*.deb >/dev/null 2>&1; then
  sed -i -E 's#https?://(archive|security)\.ubuntu\.com#http://mirrors.aliyun.com#g' /etc/apt/sources.list
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q --download-only libegl1 libgl1 libgl1-mesa-dri libegl-mesa0 libgbm1 libgles2
  mkdir -p /data/envs/monohair-debs && cp /var/cache/apt/archives/*.deb /data/envs/monohair-debs/
fi
DEBIAN_FRONTEND=noninteractive dpkg -i /data/envs/monohair-debs/*.deb

# python env
[ -x $ENV/bin/python ] || uv venv --python /usr/bin/python3.10 $ENV
uv pip install --python $ENV/bin/python --index-url $IDX torch==2.4.1 torchvision==0.19.1
uv pip install --python $ENV/bin/python --index-url $IDX \
  numpy==1.23.5 scipy==1.13.1 open3d==0.18.0 trimesh==3.12.6 opencv-python-headless==4.10.0.84 \
  tqdm==4.66.4 Pillow==10.3.0 matplotlib==3.9.0 einops==0.8.0 easydict==1.13 PyYAML==6.0.1 termcolor==2.4.0 \
  pyntcloud==0.3.1 pandas==2.2.2 moderngl==5.10.0 ConfigArgParse==1.7
$ENV/bin/python - <<'PY'
import torch, torchvision, numpy, scipy, open3d, trimesh, cv2, moderngl, einops, easydict, pyntcloud, configargparse
print("torch", torch.__version__, "cuda", torch.version.cuda, "avail", torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")
x = torch.randn(1024, 1024, device="cuda"); print("matmul ok", float((x @ x).sum()) == float((x @ x).sum()))
print("numpy", numpy.__version__, "open3d", open3d.__version__, "cv2", cv2.__version__)
ctx = moderngl.create_context(standalone=True, backend="egl", libgl="libGL.so.1", libegl="libEGL.so.1")
print("moderngl EGL", ctx.info["GL_RENDERER"], ctx.info["GL_VERSION"])
PY
echo ENV_BUILD_OK
