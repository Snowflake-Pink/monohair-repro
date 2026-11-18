#!/usr/bin/env python3
"""Export face assets in a landmark-matched frame or a template initialization."""
import argparse
import json
import shutil
import sys
from pathlib import Path
import numpy as np
from geometry import fit_similarity, transform_points, read_obj, write_obj, read_monohair_transform


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, help='Directory produced by run.py')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--target-landmarks', help='JSON with anchors, unit, frame from the same person/hair asset')
    mode.add_argument('--init-monohair-template', action='store_true', help='Approximate initialization only; not true hair alignment')
    parser.add_argument('--model-tsfm', help='Optional original MonoHair model_tsfm.dat, applied after template mapping')
    parser.add_argument('--output', required=True)
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    try:
        source, output = Path(args.source).resolve(), Path(args.output).resolve()
        if source == output:
            raise ValueError('Use a different output directory for aligned assets.')
        if output.exists() and any(output.iterdir()) and not args.overwrite:
            raise ValueError('Output directory is not empty. Use --overwrite or another path.')
        source_points = json.loads((source / 'landmarks.json').read_text())
        if args.init_monohair_template:
            matrix = np.load(source / 'parameters.npz')['face_to_template']
            status, rmse, names, frame = 'template_initialization_only', None, [], 'monohair_template'
        else:
            target = json.loads(Path(args.target_landmarks).read_text())
            if target.get('unit') not in ('meter', 'millimeter'):
                raise ValueError('Target JSON must specify unit: meter or millimeter.')
            names = sorted(set(source_points['anchors']) & set(target.get('anchors', {})))
            if len(names) < 3:
                raise ValueError('Need at least 3 matching non-collinear named anchors (prefer eyes, nose, chin).')
            points = np.array([source_points['anchors'][k] for k in names])
            targets = np.array([target['anchors'][k] for k in names], float)
            if target['unit'] == 'millimeter':
                targets *= .001
            matrix, rmse = fit_similarity(points, targets)
            status, frame = 'landmark_registered_requires_visual_check', target.get('frame', 'target')
        if args.model_tsfm:
            if frame != 'monohair_template':
                raise ValueError('--model-tsfm only accepts landmarks in the original monohair_template frame.')
            matrix = read_monohair_transform(args.model_tsfm) @ matrix
            frame = 'monohair_transformed_bust'
        output.mkdir(parents=True, exist_ok=True)
        for filename in ['face.obj', 'head_proxy.obj', 'scalp.obj']:
            vertices, faces, uv, ft = read_obj(source / filename)
            name = 'face' if filename == 'face.obj' else ('head' if filename == 'head_proxy.obj' else None)
            write_obj(output / filename, transform_points(vertices, matrix), faces,
                      uv if len(uv) else None, ft if len(uv) else None, material=name)
        for filename in ['face.mtl', 'head.mtl', 'face_texture.png', 'head_texture.png']:
            shutil.copyfile(source / filename, output / filename)
        transformed = {k: transform_points([p], matrix)[0].tolist() for k, p in source_points['anchors'].items()}
        (output / 'landmarks.json').write_text(json.dumps(dict(unit='meter', frame=frame, anchors=transformed), indent=2))
        (output / 'alignment.json').write_text(json.dumps(dict(status=status, unit='meter', frame=frame,
            source=str(source), source_to_output=matrix.tolist(), anchor_names=names, anchor_rmse_m=rmse,
            note='Registration residual is not reconstruction accuracy. Inspect face/hair overlap in Blender; no scalp-root guarantee.'), indent=2))
        print(f'Exported: {output}\nStatus: {status}\nAnchor residual: {rmse}')
        return 0
    except (ValueError, OSError, KeyError) as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
