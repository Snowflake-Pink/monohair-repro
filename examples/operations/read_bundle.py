"""Independent B-side consumer example: Python + NumPy only.

python examples/operations/read_bundle.py runs/operations/big_wavy_cut_perm
Use current for initial positions, rest for constitutive targets. Do not replace
rest with current when building bending constraints, or the perm is discarded.
"""
import argparse
import json
from pathlib import Path

import numpy as np


def load_bundle(folder):
    folder=Path(folder)
    manifest=json.loads((folder/'manifest.json').read_text())
    if manifest.get('schema_version')!='1.0' or manifest.get('status')!='ready':
        raise ValueError('expected a ready schema 1.0 bundle')
    with np.load(folder/'rod_state.npz',allow_pickle=False) as archive:
        state={key:archive[key] for key in archive.files}
    positions, rest, offsets=state['positions_m'],state['rest_positions_m'],state['offsets']
    if positions.shape!=rest.shape or positions.ndim!=2 or positions.shape[1]!=3 or offsets[-1]!=len(positions):
        raise ValueError('invalid rod topology')
    ids=state['strand_ids']
    if not np.array_equal(ids,np.arange(len(offsets)-1)):raise ValueError('original ID space changed')
    roots=offsets[:-1][np.diff(offsets)>0].copy()
    return {'current':positions,'rest':rest,'offsets':offsets,'strand_ids':ids,'clamped_root_point_ids':roots,
            'rest_edge_lengths':state['rest_edge_lengths_m'], 'root_normals':state['root_normals'],
            'material':json.loads((folder/'material.json').read_text()),
            'coordinate_system':'blender_z_up_centered_v1','units':'m'}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('bundle');args=parser.parse_args()
    result=load_bundle(args.bundle)
    print(json.dumps({'strands':len(result['strand_ids']),'points':len(result['current']),
                      'clamped_roots':len(result['clamped_root_point_ids']),
                      'coordinate_system':result['coordinate_system'],'units':result['units'],
                      'notice':'consumer example only; no physical simulation executed'},indent=2))
