"""Export one closed head containing the repaired dense face and a template skull."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from geometry import read_obj, write_obj, write_ply, sample_texture, vertex_normals
from full_head import smoothstep
from head_stitch import build_stitched_head, boundary_loops
from run import bake_atlas, material
from texture_views import project_primary_details
from rendering import render_mesh, save_rgb
from viewer import write_viewer
from glb_export import write_glb


def build(base, output, atlas_size=2048):
    base, output = Path(base).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError('Use a new output directory to preserve earlier results.')
    print('Replacing template face, stitching a single head and smoothing the join...', flush=True)
    h = build_stitched_head(base)
    v, f, uv, ft = (h[key] for key in ['vertices', 'faces', 'uv', 'face_uv'])
    fv, ff, fuv, _ = read_obj(base / 'face.obj')
    source = np.array(Image.open(base / 'face_texture.png').convert('RGB'))
    source_colors = sample_texture(source, fuv)
    cheek = ((np.abs(fv[:, 0]) > .025) & (np.abs(fv[:, 0]) < .05)
             & (fv[:, 1] > -.06) & (fv[:, 1] < -.025))
    skin = np.median(source_colors[cheek], axis=0)
    colors = np.tile(skin, (len(v), 1))
    ids, valid = h['face_source_ids'], h['face_source_ids'] >= 0
    ids, source_ids = ids[valid], np.flatnonzero(valid)
    distance = cKDTree(v[h['seam_inner']]).query(v[ids])[0]
    strength = smoothstep(distance / .016)
    # A bare template scalp cannot use the source photo's fringe as a small
    # isolated hair patch. Fade above the eyebrows into inferred forehead skin.
    landmarks = np.asarray(json.loads((base / 'landmarks.json').read_text())['landmarks_68'])
    brow_top = landmarks[17:27, 1].max()
    strength *= 1 - smoothstep((fv[source_ids, 1] - brow_top - .004) / .012)
    colors[ids] = source_colors[source_ids] * strength[:, None] + skin * (1 - strength[:, None])
    print('Baking one texture for face, ears, skull and neck...', flush=True)
    atlas = bake_atlas(v, f, uv, ft, colors, skin, size=atlas_size)
    destination_uv, source_uv = np.zeros((len(v), 2)), np.zeros((len(v), 2))
    source_uv[ids] = fuv[source_ids]
    destination_uv[ids] = fuv[source_ids] * [.48, .98] + [.51, .01]
    preserve = np.zeros(len(v))
    preserve[ids] = strength
    atlas = project_primary_details(atlas, destination_uv, f[h['part'] == 1], source_uv, source, preserve)
    # A tiny separate atlas swatch gives the capped oral interior a dark material.
    x, y = int(.495 * (atlas_size - 1)), int((1 - .505) * (atlas_size - 1))
    atlas[y - 2:y + 3, x - 2:x + 3] = [45, 28, 25]
    output.mkdir(parents=True)
    material(output, 'full_head', 'full_head_texture.png')
    save_rgb(output / 'full_head_texture.png', atlas)
    write_obj(output / 'full_head.obj', v, f, uv, ft, material='full_head')
    write_ply(output / 'full_head.ply', v, f, colors)
    # Expand only UV seams for glTF and WebGL; OBJ retains welded geometry.
    pairs, inverse = np.unique(np.column_stack([f.ravel(), ft.ravel()]), axis=0, return_inverse=True)
    gv, guv, gf = v[pairs[:, 0]], uv[pairs[:, 1]], inverse.reshape(-1, 3)
    gn = vertex_normals(v, f)[pairs[:, 0]]
    gc = sample_texture(atlas, guv)
    write_glb(output / 'full_head.glb', gv, gf, guv, atlas,
              extras=dict(unit='meter', face_source=str(base), skull_ears_neck='template_prior',
                          face_boundary='trimmed and stitched with local geometric and color smoothing'), normals=gn)
    write_viewer(output / 'viewer.html', [('full_head', gv, gf, gc),
                 ('face', fv, ff, source_colors)],
                 model_textures={'full_head': (atlas, guv), 'face': (source, fuv)},
                 model_normals={'full_head': gn},
                 default_model='full_head', model_labels={'full_head': '完整头部 · 本人面部', 'face': '原始面部（对比）'})
    preview = output / 'previews'
    preview.mkdir()
    cells = []
    for name, yaw in [('front', 0), ('left', -65), ('right', 65), ('back', 180)]:
        image = render_mesh(gv, gf, gc, uv=guv, texture=atlas, size=520, yaw=yaw)
        save_rgb(preview / f'head_{name}.png', image)
        cells.append(Image.fromarray(image))
        if name in ('front', 'right'):
            save_rgb(preview / f'clay_{name}.png', render_mesh(v, f, size=520, yaw=yaw, clay=True))
    board = Image.new('RGB', (1040, 1120), 'white')
    draw = ImageDraw.Draw(board)
    for i, image in enumerate(cells):
        x, y = (i % 2) * 520, (i // 2) * 560
        board.paste(image, (x, y + 40))
        draw.text((x + 15, y + 12), ['FRONT / personalized face', 'LEFT / complete head',
                                   'RIGHT / complete head', 'BACK / template prior'][i], fill='black')
    board.save(output / 'overview.png')
    edges = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    unique, counts = np.unique(edges, axis=0, return_counts=True)
    graph = coo_matrix((np.ones(len(unique)), (unique[:, 0], unique[:, 1])), shape=(len(v), len(v)))
    components = connected_components(graph, directed=False)[0]
    if components != 1 or not np.all(counts == 2):
        raise ValueError('The exported head must be one closed manifold component.')
    triangle_area = np.linalg.norm(np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]]), axis=1) / 2
    manifest = dict(method='Dense personalized face replaces template face; boundary stitching and local Taubin smoothing',
        source=str(base), unit='meter', scale='assumed 63mm eye-center distance',
        geometry=dict(vertices=len(v), triangles=len(f), connected_components=int(components),
                      boundary_edges=int(np.sum(counts == 1)), nonmanifold_edges=int(np.sum(counts > 2)),
                      minimum_triangle_area_m2=float(triangle_area.min()),
                      source_face_vertices_retained=int(valid.sum()),
                      source_face_vertices_total=len(fv),
                      euler_characteristic=int(len(v) - len(unique) + len(f))),
        regions=dict(face='estimated from subject photos; boundary smoothed',
                     ears_skull_scalp_neck='MonoHair template prior, approximate',
                     hair='not reconstructed; scalp is bare and hair assets are not attached',
                     mouth='closed internal cap; no recovered teeth or oral anatomy'),
        limitations=['This is a complete personalized demonstration mesh, not a validated full-head scan.',
                     'Boundary texture uses a smooth skin-color transition; unobserved scalp/back have uniform skin color.',
                     'The imported face texture retains the prior local nostril-shadow retouch.'])
    (output / '结果说明.md').write_text('''# 含本人面部的完整3D头部

主文件：full_head.glb，单文件包含完整头部、本人面部和纹理，可直接导入 Blender。
OBJ版本：full_head.obj + full_head.mtl + full_head_texture.png，三个文件放在一起。
viewer.html 默认显示完整头部，可旋转查看正面、左右和后脑；原面部仅作为下拉对比选项。

模型已移除模板原有面部，接入本人稠密面部，并连接到耳朵、头壳与颈部；连接处做局部平滑，颈部底部和口腔内部封口。不是两张脸叠放。OBJ几何为单个闭合连通表面，GLB因UV接缝展开顶点。

正面五官来自本人照片的模型估计和纹理。耳朵、后脑、头皮和颈部采用模板补全；后脑纹理为近似肤色。本版为裸头皮，未生成真实发丝。鼻部沿用已清理的纹理；口腔封口不含真实牙齿。

这是可演示、可导出的完整头部，尚未验证真人全头扫描精度，也未与对应MonoHair发丝资产完成最终配准。所有处理均在本机完成。
''')
    manifest['files'] = {str(p.relative_to(output)): dict(bytes=p.stat().st_size,
                               sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                         for p in output.rglob('*') if p.is_file()}
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(json.dumps(manifest['geometry'], indent=2), flush=True)
    print(f'Done: {output}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    build(args.base, args.output)
