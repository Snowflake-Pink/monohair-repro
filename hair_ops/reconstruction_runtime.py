"""Discover local reconstruction dependencies and launch an isolated process."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

SOURCE = Path(__file__).resolve().parents[1]/'integrations/photo_head/reconstruction_source'


def configuration(root):
    root = Path(root).resolve()
    location = Path(os.environ.get('HAIR_RECON_CONFIG', root/'reconstruction.local.json'))
    value = json.loads(location.read_text()) if location.is_file() else {}
    defaults = {
        'python': os.environ.get('HAIR_RECON_PYTHON', sys.executable),
        'model_assets': str(SOURCE/'assets'),
        'parser_source': str(SOURCE.parents[2]/'third_party/MonoHair/submodules/face-parsing.PyTorch'),
        'parser_checkpoint': str(Path.home()/'Library/Caches/face-colmap-venv/face_parsing_79999.pth'),
        'saliency_model': str(Path.home()/'.u2net/u2net.onnx'),
        'cache': str(Path.home()/'.cache/monohair-reconstruction'),
        'selected_frames': 180,
        'candidate_interval': .2,
        'maximum_polygons': 120000,
    }
    defaults.update(value)
    defaults.update(data_root=str(root), source_root=str(SOURCE))
    return defaults


@lru_cache(maxsize=8)
def _python_check(python):
    try:
        result = subprocess.run([python, '-c', 'import numpy,scipy,cv2,torch,trimesh,onnxruntime,PIL,rtree;print("ok")'],
                                capture_output=True, text=True, timeout=45)
        return None if result.returncode == 0 else result.stderr[-600:]
    except (OSError, subprocess.SubprocessError) as error:
        return str(error)


@lru_cache(maxsize=8)
def _engine_check(cache, source_hash):
    """Probe actual hardware support, not only the operating system name."""
    try:
        folder = Path(cache); folder.mkdir(parents=True, exist_ok=True)
        binary = folder/'reconstruct'; stamp = binary.with_suffix('.sha256')
        if not binary.is_file() or not stamp.is_file() or stamp.read_text() != source_hash:
            subprocess.run(['xcrun', 'swiftc', '-parse-as-library', str(SOURCE/'workbench_pipeline/reconstruct.swift'),
                            '-o', str(binary)], capture_output=True, text=True, check=True, timeout=90)
            stamp.write_text(source_hash)
        result = subprocess.run([binary, '--check'], capture_output=True, text=True, check=True, timeout=20)
        return None if result.stdout.strip() == 'supported' else '本机 RealityKit 不支持摄影测量'
    except (OSError, subprocess.SubprocessError) as error:
        return '摄影测量引擎检查失败：'+str(error)[:400]


def hairstyles(root):
    result = []
    for path in sorted((Path(root)/'assets').glob('*/asset.json')):
        try:
            cfg = json.loads(path.read_text())
            if cfg.get('head_adapter', {}).get('reconstruction_job_id'):
                continue
            required = [Path(root)/cfg[key] for key in ('hair_path', 'bust_path', 'scalp_path')]
            if all(p.is_file() for p in required) and cfg.get('input_units') == 'm' and cfg.get('input_coordinate_system') == 'monohair_y_up':
                result.append({'id': cfg['asset_id'], 'name': cfg.get('description', cfg['asset_id'])})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return result


def capabilities(root):
    config = configuration(root); missing = []
    for command in ('ffprobe', 'ffmpeg', 'xcrun'):
        if not shutil.which(command):
            missing.append('缺少 '+command)
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        missing.append('真实三视频扫描目前需要支持 RealityKit 的 Apple Silicon Mac')
    elif shutil.which('xcrun'):
        error = _engine_check(config['cache'], hashlib.sha256((SOURCE/'workbench_pipeline/reconstruct.swift').read_bytes()).hexdigest())
        if error:
            missing.append(error)
    for key, description in [('model_assets', '3DDFA 模型目录'), ('parser_source', 'BiSeNet 解析源码'),
                             ('parser_checkpoint', 'BiSeNet 分割权重'), ('saliency_model', 'U2Net 主体分割权重')]:
        path = Path(config[key])
        exists = (path/'model.py').is_file() if key == 'parser_source' else ((path/'mb1_120x120.pth').is_file() if key == 'model_assets' else path.is_file())
        if not exists:
            missing.append('缺少 '+description+'；请配置 reconstruction.local.json')
    for name in ('FaceBoxesProd.pth', 'bfm_noneck_v3.pkl', 'param_mean_std_62d_120x120.pkl', 'tri.pkl', 'head_template.obj', 'template_landmarks.json'):
        if not (Path(config['model_assets'])/name).is_file():
            missing.append('模型目录缺少 '+name)
    if not (Path(config['model_assets']).parent/'assets_manifest.json').is_file():
        missing.append('模型目录上一级缺少 assets_manifest.json，无法校验来源')
    python_error = _python_check(config['python'])
    if python_error:
        missing.append('重建 Python 依赖未就绪：'+python_error)
    installed = hairstyles(root)
    if not installed:
        missing.append('尚未安装可适配的头发/头皮资产；请先还原 photo_head 模型包')
    return dict(available=not missing, missing=missing, hairstyles=installed, backend='Apple RealityKit',
                slots=['level', 'high', 'low'], maximum_video_bytes=1024**3, maximum_duration_seconds=180,
                minimum_free_bytes=8*1024**3)


def run(context):
    config = configuration(context.jobs.root)
    if shutil.disk_usage(context.folder).free < 8*1024**3:
        raise ValueError('重建至少需要 8 GiB 可用磁盘空间')
    state = json.loads((context.folder/'state.json').read_text())
    config.update(job_id=context.id, job_root=str(context.folder), name=state['name'],
                  videos=[dict(slot=slot, **state['videos'][slot], source=str(context.folder/state['videos'][slot]['path']))
                          for slot in ('level', 'high', 'low')])
    installed = hairstyles(context.jobs.root)
    choice = state.get('hairstyle') or installed[0]['id']
    if choice not in {item['id'] for item in installed}:
        raise ValueError('所选发型未安装或不能适配')
    config['hairstyle'] = choice
    (context.folder/'config.json').write_text(json.dumps(config, ensure_ascii=False, indent=2))
    def event(event):
        path, key, kind = event.pop('path', None), event.pop('key', None), event.get('kind')
        if path:
            context.artifact(key, path, kind=kind, **{k: v for k, v in event.items() if k != 'kind'})
        else:
            context.emit(**event)
    context.process([config['python'], SOURCE/'workbench_pipeline/run.py', context.folder/'config.json'],
                    cwd=SOURCE, event_handler=event)
    result = json.loads((context.folder/'result.json').read_text())
    return result
