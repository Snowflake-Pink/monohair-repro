"""CLI used by the workbench worker. Emits real artifacts and stage progress."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent/'video_colmap')]
from workbench_pipeline.media import probe_video, extract_video, select_frames
from workbench_pipeline.segment import segment_frames
from workbench_pipeline.scalp import build_scalp
from workbench_pipeline.fit_hair import fit_hairstyle


def emit(**event):
    print('HEAD_EVENT '+json.dumps(event, ensure_ascii=False, allow_nan=False), flush=True)


def command(args):
    proc = subprocess.Popen(list(map(str, args)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    for line in proc.stdout:
        print(line.rstrip(), flush=True)
    if proc.wait():
        raise RuntimeError('子程序失败：'+' '.join(map(str, args[:2])))


def compile_tool(source, binary, library=False):
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()
    stamp = binary.with_suffix('.sha256')
    if not binary.is_file() or not stamp.exists() or stamp.read_text() != fingerprint:
        args = ['xcrun', 'swiftc']+(['-parse-as-library'] if library else [])+[source, '-o', binary]
        command(args); stamp.write_text(fingerprint)


def main():
    config = json.loads(Path(sys.argv[1]).read_text()); root = Path(config['job_root'])
    cache = Path(config['cache']); cache.mkdir(parents=True, exist_ok=True)
    emit(stage='preflight', progress=None, message='检查视频、重建引擎和模型依赖')
    tools = dict(reconstruct=cache/'reconstruct', export=cache/'export_obj')
    compile_tool(HERE/'reconstruct.swift', tools['reconstruct'], library=True)
    compile_tool(HERE.parent/'video_colmap/export_obj.swift', tools['export'])
    supported = subprocess.check_output([tools['reconstruct'], '--check'], text=True).strip()
    if supported != 'supported':
        raise RuntimeError('当前 Mac 不支持 RealityKit 摄影测量')
    metadata = []
    for video in config['videos']:
        with open(video['source'], 'rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != video['sha256']:
            raise ValueError('上传视频发生变化，已停止重建')
        metadata.append(dict(video, **probe_video(video['source'])))
    (root/'video_metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
    records = []
    for index, video in enumerate(metadata):
        records.extend(extract_video(video['source'], root, video_index=index, interval=config['candidate_interval'], emit=emit))
    (root/'frames.json').write_text(json.dumps(records, ensure_ascii=False, indent=2))
    selected = select_frames(records, config['selected_frames'])
    (root/'selected_frames.json').write_text(json.dumps(selected, ensure_ascii=False, indent=2))
    emit(stage='extract', progress=1., counts={'extracted': len(records), 'selected': len(selected), 'rejected': len(records)-len(selected)}, message='已按连续视角与清晰度筛选重建画面')
    kept, rejected = segment_frames(config, selected, emit)
    (root/'masked_frames.json').write_text(json.dumps(kept, ensure_ascii=False, indent=2))
    (root/'rejected_frames.json').write_text(json.dumps(rejected, ensure_ascii=False, indent=2))
    emit(stage='reconstruct', progress=0., counts={'registered': 0, 'selected': len(kept)}, message='摄影测量引擎启动，正在匹配真实视角')
    raw = root/'raw'; raw.mkdir()
    command([tools['reconstruct'], root, raw, len(kept), config['maximum_polygons']])
    poses = json.loads((raw/'poses.json').read_text())
    emit(stage='export', progress=None, counts={'registered': len(poses), 'selected': len(kept)}, message='扫描完成，正在导出真实网格与照片纹理')
    command([tools['export'], raw/'head.usdz', raw/'head.obj'])
    # Locate the current chin before normalizing: masks may retain shoulders.
    command([sys.executable, HERE/'scan.py', '--scan-dir', raw, '--out', root/'scan',
             '--model-assets', config['model_assets'], '--cap-neck', '--render-size', '300'])
    emit(stage='export', kind='scan', key='scan-glb', path=str(root/'scan/head.glb'), progress=1., message='真实扫描网格已就绪')
    emit(stage='export', kind='overview', key='scan-overview', path=str(root/'scan/contact_sheet.jpg'), message='真实网格六视角检查')
    build_scalp(config, emit)
    emit(stage='scalp', kind='head', key='head-glb', path=str(root/'head/head.glb'), message='完整无发头部已就绪')
    emit(stage='validate', progress=None, message='独立回读模型、检查拓扑和照片纹理')
    import numpy as np
    import trimesh
    mesh = trimesh.load(root/'head/head.obj', process=False)
    welded = mesh.copy(); welded.merge_vertices(merge_tex=True, merge_norm=True)
    if not np.isfinite(mesh.vertices).all() or not welded.is_watertight or not welded.is_winding_consistent:
        raise ValueError('头部未通过封闭性/法线检查，请检查素材中的遮挡与表情变化')
    if len(welded.split(only_watertight=False)) != 1:
        raise ValueError('头部存在断开的组件，未发布为工作台资产')
    glb = trimesh.load(root/'head/head.glb', force='mesh', process=False)
    if len(glb.faces) != len(mesh.faces) or not np.allclose(glb.bounds, mesh.bounds, atol=1e-6):
        raise ValueError('OBJ 与 GLB 独立回读不一致')
    report = dict(passed=True, watertight=True, winding_consistent=True, triangles=len(mesh.faces),
                  input_videos=[dict(slot=v['slot'], sha256=v['sha256'], filename=v['filename']) for v in metadata],
                  selected_frames=len(kept), registered_cameras=len(poses),
                  scalp='estimated from current scan plus anatomical prior; not observed underneath hair')
    (root/'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    emit(stage='validate', kind='validation', key='validation', path=str(root/'validation.json'), progress=1., message='头部模型独立检查通过')
    result = fit_hairstyle(config, emit)
    (root/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    emit(stage='load', progress=None, message='模型与发型已就绪，登记到现有工作台')


if __name__ == '__main__':
    main()
