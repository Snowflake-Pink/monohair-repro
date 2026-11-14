"""Optional photo appearance, independent of strand geometry and operators.

The asset explicitly names one PNG atlas; OBJ material libraries are never
followed. UVs are stored per triangle corner to preserve seams.
"""
from pathlib import Path

import numpy as np

def triangle_uv(path):
    uv, faces = [], []
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        fields = line.split('#', 1)[0].split()
        if not fields:
            continue
        if fields[0] == 'vt':
            uv.append([float(x) for x in fields[1:3]])
        elif fields[0] == 'f':
            corners = []
            for value in fields[1:]:
                indices = value.split('/')
                if len(indices) < 2 or not indices[1]:
                    raise ValueError('photo head requires a UV for every face corner')
                index = int(indices[1])
                index = index - 1 if index > 0 else len(uv) + index if index < 0 else -1
                if not 0 <= index < len(uv):
                    raise ValueError('UV index outside texture coordinates')
                corners.append(index)
            if len(corners) < 3:
                raise ValueError('face requires at least three UV corners')
            faces.extend((corners[0], corners[i], corners[i+1]) for i in range(1, len(corners)-1))
    values = np.asarray(uv, dtype=float)
    if values.ndim != 2 or values.shape[1] != 2 or not np.isfinite(values).all():
        raise ValueError('expected finite OBJ UV coordinates')
    return values[np.asarray(faces, dtype=np.int64)].astype('<f4')


def png_bytes(path):
    raw = Path(path).read_bytes()
    if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('head texture must be a PNG atlas')
    return np.frombuffer(raw, dtype='u1')


def appearance_arrays(state):
    if 'bust_texture' not in state.inputs:
        return {}
    uv = triangle_uv(state.inputs['bust']['path'])
    if uv.shape != (len(state.bust_f), 3, 2):
        raise ValueError('UV triangles differ from bust geometry')
    return {'bust_uv': uv, 'bust_texture_png': png_bytes(state.inputs['bust_texture']['path'])}
