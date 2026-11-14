"""Adapt a reconstructed head to the existing file-based workbench contract.

Run: python -m hair_ops.import_head --help
No reconstruction, GPU, Blender, FLAME vertex IDs, or source-project imports.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
import sys
import tempfile

import numpy as np
from scipy.spatial import cKDTree

from . import io
from .head_surface import triangle_uv, png_bytes


def similarity(matrix):
    matrix = np.asarray(matrix, dtype=float)
    if matrix.shape != (4,4) or not np.isfinite(matrix).all() or not np.allclose(matrix[3], [0,0,0,1]):
        raise ValueError('alignment must be a finite affine 4x4 matrix')
    rotation = matrix[:3,:3]
    scale2 = float(np.sum(rotation * rotation) / 3)
    if scale2 <= 0 or np.linalg.det(rotation) <= 0 or not np.allclose(rotation.T @ rotation, np.eye(3)*scale2, rtol=1e-6, atol=scale2*1e-7):
        raise ValueError('alignment must be a positive similarity (no reflection or shear)')
    return matrix


def transform_obj(source, target, matrix, *, material=False):
    """Preserve face/UV indices; discard stale normals and material references."""
    lines = ['mtllib head.mtl\n', 'usemtl photo_head\n'] if material else []
    for raw in Path(source).read_text(encoding='utf-8-sig').splitlines():
        fields = raw.split('#',1)[0].split()
        if not fields:
            continue
        if fields[0] == 'v':
            point = np.asarray(fields[1:4], float) @ matrix[:3,:3].T + matrix[:3,3]
            lines.append('v ' + ' '.join(f'{x:.12g}' for x in point) + '\n')
        elif fields[0] == 'f':
            lines.append('f ' + ' '.join('/'.join(x.split('/')[:2]).rstrip('/') for x in fields[1:]) + '\n')
        elif fields[0] == 'vt':
            lines.append(raw + '\n')
    Path(target).write_text(''.join(lines), encoding='utf-8')


def import_head(head_dir, hair, out, *, asset_id, hair_kind, head_to_hair=None, hair_in_head_space=False):
    """Create OUT/asset.json; existing inputs and destinations are preserved.

    head_to_hair maps head coordinates (metres, Y up, face +Z) to the
    supplied native MonoHair hair frame. Never silently estimates registration.
    """
    head_dir, hair, out = Path(head_dir).resolve(), Path(hair).resolve(), Path(out).resolve()
    if out.exists():
        raise FileExistsError(f'preserving existing destination: {out}')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', asset_id):
        raise ValueError('asset_id must use letters, digits, underscore or dash')
    if hair_kind not in ('reconstructed', 'procedural_test'):
        raise ValueError('declare reconstructed or procedural_test hair')
    if (head_to_hair is None) == (not hair_in_head_space):
        raise ValueError('explicit alignment required: head_to_hair OR hair_in_head_space')
    matrix = similarity(np.eye(4) if hair_in_head_space else head_to_hair)
    sources = {'head': head_dir/'head.obj', 'scalp': head_dir/'scalp.obj',
               'texture': head_dir/'head_texture.png', 'hair': hair}
    hashes = {key: io.digest(path) for key,path in sources.items()}
    bv, _ = io.read_obj(sources['head']); io.read_obj(sources['scalp'])
    triangle_uv(sources['head']); png_bytes(sources['texture'])
    points, offsets = io.read_hair(hair)
    if not np.any(np.diff(offsets) >= 2):
        raise ValueError('hair has no usable root-to-tip strands')
    roots = points[offsets[:-1][np.diff(offsets) >= 2]]
    # This diagnostic is deliberately named vertex distance, not surface contact.
    aligned = bv @ matrix[:3,:3].T + matrix[:3,3]
    distances = cKDTree(aligned).query(roots)[0]
    provenance = head_dir/'manifest.json'
    source_provenance = io.read_json(provenance) if provenance.is_file() else {'status':'not supplied'}
    if provenance.is_file():
        sources['manifest'] = provenance; hashes['manifest'] = io.digest(provenance)
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.head-import-', dir=out.parent))
    try:
        transform_obj(sources['head'], staging/'head.obj', matrix, material=True)
        transform_obj(sources['scalp'], staging/'scalp.obj', matrix)
        shutil.copyfile(sources['texture'], staging/'head_texture.png')
        (staging/'head.mtl').write_text('newmtl photo_head\nKd 1 1 1\nmap_Kd head_texture.png\n')
        cfg = {'schema_version':'1.0', 'asset_id':asset_id, 'input_units':'m',
               'input_coordinate_system':'monohair_y_up', 'point_order':'root_to_tip',
               'working_coordinate_system':'blender_z_up_centered_v1',
               'hair_path':str(hair), 'bust_path':str(out/'head.obj'),
               'scalp_path':str(out/'scalp.obj'), 'bust_texture_path':str(out/'head_texture.png'),
               'head_adapter':{'head_to_hair':matrix.tolist(), 'hair_kind':hair_kind,
                               'source_provenance':source_provenance,
                               'real_hair_contact_verified':False,
                               'root_to_head_vertex_distance_mm':{'median':float(np.median(distances)*1000),
                                                                 'p95':float(np.percentile(distances,95)*1000)},
                               'sources':{k:{'path':str(p),'sha256':hashes[k]} for k,p in sources.items()}}}
        io.save_json(staging/'asset.json', cfg)
        for key,path in sources.items():
            if io.digest(path) != hashes[key]:
                raise ValueError(f'input changed during import: {key}')
        staging.rename(out)
    finally:
        if staging.exists(): shutil.rmtree(staging)
    return out/'asset.json'


def main(argv=None):
    parser = argparse.ArgumentParser(description='将独立照片头模适配到剪烫染工作台；不会重建头发')
    parser.add_argument('--head-dir', required=True, help='contains head.obj, scalp.obj, head_texture.png')
    parser.add_argument('--hair', required=True, help='existing root-to-tip MonoHair .hair in metres')
    parser.add_argument('--out', required=True, help='new data-root/assets/ASSET_ID directory')
    parser.add_argument('--asset-id', required=True)
    parser.add_argument('--hair-kind', required=True, choices=['reconstructed','procedural_test'])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--head-to-hair', help='JSON {"matrix": [[...], ...]} with column-vector 4x4 similarity')
    group.add_argument('--hair-in-head-space', action='store_true', help='declare that hair already shares head coordinates')
    args = parser.parse_args(argv)
    try:
        matrix = io.read_json(args.head_to_hair)['matrix'] if args.head_to_hair else None
        result = import_head(args.head_dir, args.hair, args.out, asset_id=args.asset_id,
                             hair_kind=args.hair_kind, head_to_hair=matrix, hair_in_head_space=args.hair_in_head_space)
        print(result)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'Head import failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
