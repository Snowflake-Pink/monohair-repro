"""Export real saved MonoHair curves for the local interactive comparison demo.

This is a presentation adapter, not a new haircut implementation.  Every
export validates the complete saved haircut before sampling whole original
curves with the same seed.  The binary protocol is little-endian, four-byte
aligned, and directly readable by browser typed arrays.
"""
from __future__ import annotations

import argparse
import copy
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import sys
import uuid

import numpy as np

try:
    from . import haircut_animation_data as animation
    from . import haircut_tool as core
except ImportError:
    import haircut_animation_data as animation
    import haircut_tool as core


REPO_ROOT = Path(__file__).resolve().parents[1]
ASSET_CONFIGS = {name: f'assets/{name}/asset.json' for name in ('big_wavy1', 'short_curly1')}
ARRAY_DTYPES = {
    'pos': '<f4', 'after_pos_for_fixed_topology': '<f4',
    'off': '<u4', 'counts': '<u4', 'after_counts': '<u4', 'ids': '<u4',
    'cut_mask': 'u1', 'cut_frame': '<i4', 'cut_points': '<f4',
    'region_labels': 'i1', 'region_mask': 'u1', 'sweep_u': '<f4',
    'clip_pos': '<f4', 'clip_off': '<u4', 'clip_counts': '<u4',
    'clip_owner': '<u4', 'clip_cut_frame': '<i4', 'clip_centers': '<f4',
    'bust_v': '<f4', 'bust_f': '<u4',
}


def _path(value, suffix=None, must_exist=True):
    path = Path(value)
    path = path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()
    if not path.is_relative_to(REPO_ROOT.resolve()):
        raise ValueError('demo paths must stay inside the project')
    if suffix is not None and path.suffix.lower() != suffix:
        raise ValueError(f'expected a {suffix} file')
    if must_exist and not path.is_file():
        raise FileNotFoundError(path)
    return path


def _relative(path):
    return Path(path).resolve().relative_to(REPO_ROOT.resolve()).as_posix()


def _read_optional(path):
    return core.read_json(path) if path.is_file() else None


def _file_if_exists(path):
    path = _path(path, must_exist=False)
    return _relative(path) if path.is_file() else None


def _preset(preset_id, label, asset_id, description, run_dir=None, links=(), animation_npz=None):
    config = _path(ASSET_CONFIGS[asset_id], '.json')
    cfg = core.read_json(config)
    candidate = _path(run_dir, must_exist=False) if run_dir else None
    after = candidate / 'after.hair' if candidate else _path(cfg['hair_path'], '.hair')
    plan_path = candidate / 'plan.json' if candidate else None
    plan = _read_optional(plan_path) if plan_path else None
    run_meta = _read_optional(candidate / 'run_meta.json') if candidate else None
    metrics_path = candidate / 'metrics.json' if candidate else None
    target = plan.get('source_target') if plan else None
    target_path = _file_if_exists(target) if target else None
    # A run's workflow is one level above its candidates/ directory.
    workflow = candidate.parent.parent / 'workflow.md' if candidate else None
    operations = plan.get('operations', []) if plan else []
    parameters = dict(operations[0]) if operations else {}
    if run_meta:
        parameters.update(run_meta.get('parameters', {}))
    if parameters:
        parameters.setdefault('region', 'all')
    return {
        'id': preset_id, 'label': label, 'asset_id': asset_id,
        'description': description, 'available': after.is_file(),
        'after_path': _relative(after), 'asset_config': _relative(config),
        'run_dir': _relative(candidate) if candidate else None,
        'plan_path': _relative(plan_path) if plan_path and plan_path.is_file() else None,
        'target_path': target_path,
        'metrics_path': _relative(metrics_path) if metrics_path and metrics_path.is_file() else None,
        'workflow_path': _relative(workflow) if workflow and workflow.is_file() else None,
        'parameters': parameters, 'metrics': _read_optional(metrics_path) if metrics_path else None,
        'animation_npz': _file_if_exists(animation_npz) if animation_npz else None,
        'links': [{'label': title, 'path': found} for title, path in links
                  if (found := _file_if_exists(path))],
        'is_original': candidate is None, 'model_calls': 0,
    }


def catalog():
    """Return the actual local results, with stable IDs and existing file links."""
    return [
        _preset('big_wavy_original', '原始长卷发', 'big_wavy1', '未经剪发的真实 MonoHair 发丝与配套头模。',
                links=[('Blender 原始模型', 'runs/blender_original/big_wavy1_original_preview.blend')]),
        _preset('big_wavy_flat85', '平面齐剪 · 85 mm', 'big_wavy1', '早期平面切割，便于观察过于整齐的发尾。',
                'runs/bob_rules_001/candidates/c01',
                links=[('Blender 齐剪结果', 'runs/blender_after/big_wavy1_after_preview.blend')]),
        _preset('big_wavy_soft85', '柔和发尾 · 85 mm', 'big_wavy1', '沿用原始卷曲，采用固定随机种子的柔和发尾。',
                'runs/bob_soft_001/candidates/c01',
                links=[('Blender 柔和结果', 'runs/blender_soft_after/big_wavy1_after_preview.blend')]),
        _preset('simulated_c01', '模拟流程 · 第一次试剪', 'big_wavy1', '125 mm、斜率 0.08 的保守候选，未达到冻结目标。',
                'runs/simulated_agent_001/candidates/c01'),
        _preset('simulated_c02', '模拟流程 · 最终全头剪发', 'big_wavy1', '105 mm、斜率 0.18，经过独立验收的全头柔和剪发。',
                'runs/simulated_agent_001/candidates/c02',
                links=[('剪发视频', 'runs/haircut_animation_001/haircut_animation.mp4'),
                       ('Blender 动画', 'runs/haircut_animation_001/haircut_process.blend')],
                animation_npz='runs/haircut_animation_001/animation_data.npz'),
        _preset('regional_c01', '后区剪发 · 第一次试剪', 'big_wavy1', '固定后区的保守候选，其他三区保持原始头发。',
                'runs/regional_agent_001/candidates/c01'),
        _preset('regional_c02', '后区剪发 · 最终结果', 'big_wavy1', '只剪固定后区，前、左、右三区逐点保持原样。',
                'runs/regional_agent_001/candidates/c02',
                links=[('分区剪发视频', 'runs/regional_animation_001/haircut_animation.mp4'),
                       ('Blender 分区动画', 'runs/regional_animation_001/haircut_process.blend')],
                animation_npz='runs/regional_animation_001/animation_data.npz'),
        _preset('short_curly_original', '原始短卷发', 'short_curly1', '第二个真实资产，用于观察不同发型。',
                links=[('Blender 原始短卷发', 'runs/blender_short_curly_original/short_curly1_original_preview.blend')]),
        _preset('short_curly_bob', '短卷发 · 齐剪结果', 'short_curly1', '短卷发 85 mm 平面剪发候选。',
                'runs/pre_astra_001/cases/short_curly_bob/candidates/c02',
                links=[('Blender 短卷发结果', 'runs/blender_short_curly_after/short_curly1_after_preview.blend')]),
        _preset('short_curly_protected', '短卷发 · 保护长度测试', 'short_curly1', '保留长度 200 mm，显示受保护及无法达到目标的发丝。',
                'runs/pre_astra_001/cases/short_curly_protected/candidates/c01'),
    ]


@lru_cache(maxsize=2)
def _original_partition(config_path, config_sha, hair_sha, bust_sha):
    # Only labels and small metadata remain cached; the large asset is released.
    asset = core.load_asset(config_path)
    labels, partition = core.partition_asset(asset)
    return labels, partition


def _source_inputs(config_path, after_path):
    cfg = core.read_json(config_path)
    inputs = {'asset_config': config_path, 'source_hair': _path(cfg['hair_path'], '.hair'),
              'after_hair': after_path, 'bust': _path(cfg['bust_path'], '.obj')}
    for name, filename in [('run_meta', 'run_meta.json'), ('plan', 'plan.json'),
                           ('metrics', 'metrics.json'), ('region_labels', 'region_labels.npz')]:
        path = after_path.parent / filename
        if path.is_file():
            inputs[name] = path
    if 'plan' in inputs:
        plan = core.read_json(inputs['plan'])
        if plan.get('source_target'):
            inputs['target'] = _path(plan['source_target'], '.json')
    return cfg, inputs, {key: core.sha256_file(path) for key, path in inputs.items()}


def _write_binary(arrays, binary_path):
    descriptors = {}
    with binary_path.open('wb') as handle:
        for name, dtype in ARRAY_DTYPES.items():
            source = np.asarray(arrays[name])
            target_dtype = np.dtype(dtype)
            if target_dtype.kind in 'iu' and source.size:
                limits = np.iinfo(target_dtype)
                if source.min() < limits.min or source.max() > limits.max:
                    raise ValueError(f'{name} cannot be represented as {target_dtype.name}')
            converted = np.ascontiguousarray(source, dtype=target_dtype)
            if converted.dtype.kind == 'f' and not np.all(np.isfinite(converted)):
                raise ValueError(f'{name} contains non-finite coordinates')
            padding = (-handle.tell()) % 4
            handle.write(b'\0' * padding)
            descriptors[name] = {'dtype': target_dtype.name, 'shape': list(converted.shape),
                                 'byte_offset': handle.tell(), 'byte_length': converted.nbytes}
            handle.write(converted.tobytes(order='C'))
    return descriptors


def _generator_hashes():
    return {name: core.sha256_file(Path(module.__file__)) for name, module in
            [('exporter', sys.modules[__name__]), ('animation_data', animation), ('haircut_core', core)]}


def export_dataset(asset_id, after_path, out_dir, n_strands=6000, animation_npz=None):
    """Validate full saved curves, then export an exact, stable whole-curve sample.

    ``animation_npz`` is an optional existing reference only.  A fresh NPZ is
    prepared in the new cache so the requested density and independent original
    validation are identical for every preset.  Previous animation files are
    never edited.  No original curve vertices are resampled or decimated.
    """
    if asset_id not in ASSET_CONFIGS:
        raise ValueError('unsupported demo asset')
    if isinstance(n_strands, (bool, np.bool_)) or not isinstance(n_strands, (int, np.integer)) or not 1 <= n_strands <= 24000:
        raise ValueError('n_strands must be an integer from 1 through 24000')
    n_strands = int(n_strands)
    config_path, after_path = _path(ASSET_CONFIGS[asset_id], '.json'), _path(after_path, '.hair')
    out = _path(out_dir, must_exist=False)
    if out.is_file():
        raise ValueError('output must be a directory')
    cfg, inputs, hashes = _source_inputs(config_path, after_path)
    if cfg.get('asset_id') != asset_id:
        raise ValueError('asset config ID disagrees with requested asset')
    reference = _path(animation_npz, '.npz') if animation_npz else None
    generator_hashes = _generator_hashes()
    descriptor_path, binary_path = out / 'dataset.json', out / 'geometry.bin'
    if descriptor_path.exists():
        existing = core.read_json(descriptor_path)
        if (existing.get('asset_id') == asset_id and existing.get('requested_strands') == n_strands
                and existing.get('source', {}).get('sha256') == hashes
                and existing.get('generator_sha256') == generator_hashes and binary_path.is_file()
                and existing.get('sha256') == core.sha256_file(binary_path)):
            return existing
        raise FileExistsError('preserving existing dataset whose request or input hashes differ')
    if binary_path.exists() or (out / 'animation_data.npz').exists():
        raise FileExistsError('preserving existing incomplete dataset files; use a new cache directory')
    out.mkdir(parents=True, exist_ok=True)
    preparation_path = out / f'.preparing_{uuid.uuid4().hex}.npz'
    animation.prepare_animation(config_path, after_path, preparation_path, n_strands=n_strands, seed=7)
    try:
        with np.load(preparation_path, allow_pickle=False) as stored:
            arrays = {name: stored[name] for name in ARRAY_DTYPES}
            meta = json.loads(str(stored['meta']))
        all_labels, partition = _original_partition(str(config_path), hashes['asset_config'],
                                                    hashes['source_hair'], hashes['bust'])
        labels = all_labels[arrays['ids']]
        selected = meta.get('selected_region', 'all')
        if selected != 'all':
            if not np.array_equal(labels, arrays['region_labels']) or partition != meta['partition']:
                raise ValueError('regional display labels differ from independent original partition')
        arrays['region_labels'] = labels
        arrays['region_mask'] = (labels == core.REGION_NAMES.index(selected) if selected != 'all'
                                 else np.ones(len(labels), dtype=bool))
        if np.any(arrays['cut_mask'] & ~arrays['region_mask']):
            raise ValueError('dataset changes protected outside-region strands')
        meta['partition'] = copy.deepcopy(partition)
        meta['displayed_selected_strands'] = int(arrays['region_mask'].sum())
        meta['displayed_region_counts'] = {name: int(np.count_nonzero(labels == code))
                                          for code, name in enumerate(core.REGION_NAMES)}
        meta['region_description'] = 'fixed original spatial demonstration regions; not anatomical scalp zoning'
        meta['region_directions'] = {'right': '+X', 'back': '+Y', 'left': '-X', 'front': '-Y'}
        descriptors = _write_binary(arrays, binary_path)
        run_meta = _read_optional(after_path.parent / 'run_meta.json') or {}
        metrics = _read_optional(after_path.parent / 'metrics.json')
        plan = _read_optional(after_path.parent / 'plan.json') or {}
        operations = plan.get('operations', [])
        parameters = dict(operations[0]) if operations else dict(run_meta.get('parameters', {}))
        if parameters:
            parameters.setdefault('region', 'all')
        meta['parameters'] = parameters
        meta['nose_z_m'] = float(partition['reference_z_m'] + .105)
        meta['plane_z_m'] = float(run_meta.get('plane_z_m', meta['nose_z_m'] -
                                              parameters.get('cut_below_nose_mm', 105.) / 1000.))
        is_original = inputs['source_hair'] == after_path
        if metrics is None:
            metrics = {'asset_id': asset_id, 'total_strands': meta['source_strands'],
                       'cut_strands': meta['verification']['changed_strands'],
                       'constraints_passed': True if is_original else None,
                       'target_status': 'original' if is_original else 'not_evaluated',
                       'max_root_displacement_mm': 0., 'model_calls': 0}
        if metrics.get('after_sha256') and metrics['after_sha256'] != hashes['after_hair']:
            raise ValueError('saved metrics do not describe the exported after file')
        for name, path in inputs.items():
            if core.sha256_file(path) != hashes[name]:
                raise ValueError(f'input changed during demo export: {name}')
        native_npz = out / 'animation_data.npz'
        preparation_path.rename(native_npz)
        descriptor = {
            'schema_version': '1.0', 'asset_id': asset_id, 'requested_strands': n_strands,
            'model_calls': 0, 'meta': meta, 'arrays': descriptors, 'byte_order': 'little',
            'binary_file': 'geometry.bin', 'bytes': binary_path.stat().st_size,
            'sha256': core.sha256_file(binary_path), 'dataset_path': str(descriptor_path),
            'binary_path': str(binary_path), 'animation_npz': str(native_npz),
            'metrics': metrics, 'parameters': parameters, 'is_original': is_original,
            'source': {'paths': {key: _relative(path) for key, path in inputs.items()}, 'sha256': hashes,
                       'reference_animation_npz': _relative(reference) if reference else None,
                       'reference_animation_used': False,
                       'validation': 'complete saved haircut independently validated before stable whole-curve sampling'},
            'generator_sha256': generator_hashes,
            'display_notice': 'sampled real original curves without point resampling; full-asset metrics; illustrative falling tails',
        }
        descriptor_path.write_text(json.dumps(descriptor, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        return descriptor
    finally:
        if preparation_path.is_file():
            preparation_path.unlink()


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', action='store_true')
    parser.add_argument('--preset')
    parser.add_argument('--asset', default='big_wavy1')
    parser.add_argument('--after')
    parser.add_argument('--out')
    parser.add_argument('--strands', type=int, default=6000)
    args = parser.parse_args()
    if args.catalog:
        print(json.dumps(catalog(), ensure_ascii=False, indent=2))
        return
    if not args.out:
        parser.error('--out is required for export')
    if args.preset:
        preset = next((entry for entry in catalog() if entry['id'] == args.preset), None)
        if not preset:
            parser.error('unknown preset ID')
        result = export_dataset(preset['asset_id'], preset['after_path'], args.out,
                                args.strands, preset['animation_npz'])
    else:
        if not args.after:
            parser.error('--after or --preset is required')
        result = export_dataset(args.asset, args.after, args.out, args.strands)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
