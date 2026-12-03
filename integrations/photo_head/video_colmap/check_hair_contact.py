"""Strict MonoHair binary IO retained from the face reconstruction workflow."""
import struct
from pathlib import Path
import numpy as np

def read_monohair(path):
    data = Path(path).read_bytes()
    if len(data)<8:
        raise ValueError('Truncated hair header')
    strands, total = struct.unpack_from('<II', data)
    lengths = np.frombuffer(data, '<u2', count=strands, offset=8).copy()
    if int(lengths.sum())!=total or (lengths<2).any():
        raise ValueError('Invalid MonoHair strand lengths or total count')
    offset = 8+2*strands
    if len(data)!=offset+total*12:
        raise ValueError('Unexpected MonoHair file size')
    points = np.frombuffer(data, '<f4', count=total*3, offset=offset).reshape(-1, 3).copy()
    if not np.isfinite(points).all():
        raise ValueError('Nonfinite strand points')
    return lengths, points


def write_monohair(path, lengths, points):
    with Path(path).open('wb') as stream:
        stream.write(struct.pack('<II', len(lengths), len(points)))
        stream.write(np.asarray(lengths, dtype='<u2').tobytes())
        stream.write(np.asarray(points, dtype='<f4').tobytes())
