"""Minimal glTF 2.0 binary export with an embedded texture and meter coordinates."""
import io
import json
import struct
from pathlib import Path
import numpy as np
from PIL import Image
from geometry import vertex_normals


def write_glb(path, vertices, faces, uv, texture, extras=None, normals=None):
    vertices = np.asarray(vertices, dtype='<f4')
    faces = np.asarray(faces, dtype='<u4')
    uv = np.asarray(uv, dtype='<f4').copy()
    if (not np.isfinite(vertices).all() or not np.isfinite(uv).all()
            or uv.shape != (len(vertices), 2) or faces.max() >= len(vertices)):
        raise ValueError('Invalid GLB geometry or UVs.')
    # OBJ uses V-up; glTF image coordinates use V-down.
    uv[:, 1] = 1 - uv[:, 1]
    normal = np.asarray(vertex_normals(vertices, faces) if normals is None else normals, dtype='<f4')
    if normal.shape != vertices.shape or not np.isfinite(normal).all():
        raise ValueError('Invalid GLB normals.')
    png = io.BytesIO()
    Image.fromarray(np.asarray(texture, np.uint8)).save(png, format='PNG')
    binary, views = bytearray(), []
    arrays = [vertices.tobytes(), normal.tobytes(), uv.tobytes(), faces.tobytes(), png.getvalue()]
    for i, data in enumerate(arrays):
        binary.extend(b'\0' * ((-len(binary)) % 4))
        view = dict(buffer=0, byteOffset=len(binary), byteLength=len(data))
        if i < 4:
            view['target'] = 34963 if i == 3 else 34962
        views.append(view)
        binary.extend(data)
    binary.extend(b'\0' * ((-len(binary)) % 4))
    accessors = [dict(bufferView=i, componentType=5126, count=len(vertices), type=t)
                 for i, t in enumerate(['VEC3', 'VEC3', 'VEC2'])]
    accessors[0].update(min=vertices.min(0).tolist(), max=vertices.max(0).tolist())
    accessors.append(dict(bufferView=3, componentType=5125, count=int(faces.size), type='SCALAR'))
    document = dict(asset=dict(version='2.0', generator='Local face reconstruction coursework'),
        scene=0, scenes=[dict(nodes=[0])], nodes=[dict(name='Personalized complete head', mesh=0)],
        meshes=[dict(primitives=[dict(attributes=dict(POSITION=0, NORMAL=1, TEXCOORD_0=2),
                                     indices=3, material=0, mode=4)])],
        buffers=[dict(byteLength=len(binary))], bufferViews=views, accessors=accessors,
        images=[dict(bufferView=4, mimeType='image/png')],
        samplers=[dict(magFilter=9729, minFilter=9729, wrapS=33071, wrapT=33071)],
        textures=[dict(source=0, sampler=0)],
        materials=[dict(name='Head skin and face', doubleSided=False,
                        pbrMetallicRoughness=dict(baseColorTexture=dict(index=0),
                                                 metallicFactor=0., roughnessFactor=1.))],
        extras=extras or dict(unit='meter', back_and_scalp='template_prior'))
    metadata = json.dumps(document, ensure_ascii=False, separators=(',', ':')).encode()
    metadata += b' ' * ((-len(metadata)) % 4)
    total = 12 + 8 + len(metadata) + 8 + len(binary)
    Path(path).write_bytes(struct.pack('<III', 0x46546C67, 2, total)
        + struct.pack('<II', len(metadata), 0x4E4F534A) + metadata
        + struct.pack('<II', len(binary), 0x004E4942) + binary)
