"""Remove photographed nostril shadows misplaced onto lower external nose skin.

This is a local texture retouch for a 3DMM/photo correspondence error. The
estimated geometry and the true geometric cavity textures remain unchanged.
"""
import numpy as np
import cv2
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def smoothstep(value):
    value = np.clip(value, 0, 1)
    return value * value * (3 - 2 * value)


def interpolate_skin(image, mask):
    """Harmonic RGB interpolation from surrounding skin, with no invented detail."""
    y, x = np.nonzero(mask)
    count = len(y)
    index = np.full(mask.shape, -1, int)
    index[y, x] = np.arange(count)
    rows, columns, values = [], [], []
    rhs = np.zeros((count, 3))
    degree = np.zeros(count)
    for dy, dx in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
        ny, nx = y + dy, x + dx
        valid = (ny >= 0) & (ny < mask.shape[0]) & (nx >= 0) & (nx < mask.shape[1])
        row = np.flatnonzero(valid)
        neighbor = index[ny[valid], nx[valid]]
        inner = neighbor >= 0
        rows.extend(row[inner]); columns.extend(neighbor[inner]); values.extend(-np.ones(inner.sum()))
        rhs[row[~inner]] += image[ny[valid][~inner], nx[valid][~inner]]
        degree[row] += 1
    rows.extend(np.arange(count)); columns.extend(np.arange(count)); values.extend(degree)
    laplacian = coo_matrix((values, (rows, columns)), shape=(count, count)).tocsc()
    filled = image.astype(float).copy()
    filled[y, x] = np.clip(spsolve(laplacian, rhs), 0, 255)
    return filled


def remove_unsupported_shadows(image, eligible, skin_reference):
    image = np.asarray(image, np.uint8)
    eligible = np.asarray(eligible, float)
    luminance_weights = np.array([.2126, .7152, .0722])
    luminance = image @ luminance_weights
    reference = np.asarray(skin_reference) @ luminance_weights
    # Dark pixels on the anatomically selected external skin patch only.
    dark = (luminance < reference * .92) & (eligible > .15)
    if not dark.any():
        return image.copy(), np.zeros(image.shape[:2], np.uint8)
    mask = cv2.dilate(dark.astype(np.uint8), np.ones((15, 15), np.uint8))
    mask[eligible <= .10] = 0
    mask *= 255
    if np.all(mask):
        return image.copy(), np.zeros(image.shape[:2], np.uint8)
    filled = interpolate_skin(image, mask > 0)
    alpha = cv2.GaussianBlur(mask.astype(float) / 255, (9, 9), 0)
    alpha[eligible <= .05] = 0
    result = np.rint(filled * alpha[..., None] + image * (1 - alpha[..., None]))
    return np.clip(result, 0, 255).astype(np.uint8), mask


def clean_nostril_shadows(atlas, vertices, faces, uv, landmarks, accessibility, skin):
    from run import bake_atlas
    vertices, landmarks = np.asarray(vertices), np.asarray(landmarks)
    x = np.abs(vertices[:, 0] - landmarks[30, 0])
    y = vertices[:, 1]
    # Separate the lower external skin from the concave geometric nostrils.
    eligible = smoothstep((landmarks[30, 1] - .003 - y) / .004)
    eligible *= smoothstep((y - (landmarks[33, 1] - .012)) / .005)
    eligible *= smoothstep((x - .002) / .003) * smoothstep((.026 - x) / .006)
    eligible *= smoothstep((np.asarray(accessibility) - .60) / .18)
    traits = np.repeat((eligible * 255)[:, None], 3, axis=1)
    # Canonical atlas has one UV per vertex and square texture dimensions.
    zone = bake_atlas(vertices, faces, uv, faces, traits, [0, 0, 0], size=atlas.shape[0])[:, :, 0] / 255
    cleaned, mask = remove_unsupported_shadows(atlas, zone, skin)
    return cleaned, mask, eligible


def main():
    """Retouch an existing canonical-atlas result without repeating inference."""
    import argparse
    import base64
    import hashlib
    import json
    import re
    import shutil
    from pathlib import Path
    from PIL import Image, ImageDraw
    from geometry import read_obj, sample_texture, write_ply
    from rendering import render_mesh, save_rgb
    from run import create_previews
    from viewer import write_viewer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True, help='Result with canonical UV and nose accessibility NPZ')
    parser.add_argument('--output', required=True, help='New directory; previous results are preserved')
    args = parser.parse_args()
    base, output = Path(args.base).resolve(), Path(args.output).resolve()
    if output.exists():
        raise ValueError('Choose a new output directory.')
    vertices, faces, uv, _ = read_obj(base / 'face.obj')
    landmarks_json = json.loads((base / 'landmarks.json').read_text())
    landmarks = np.asarray(landmarks_json['landmarks_68'])
    texture = np.array(Image.open(base / 'face_texture.png').convert('RGB'))
    weights = np.load(base / 'texture_view_weights.npz')
    colors = sample_texture(texture, uv)
    cheek = ((np.abs(vertices[:, 0]) > .025) & (np.abs(vertices[:, 0]) < .05)
             & (vertices[:, 1] > -.06) & (vertices[:, 1] < -.025))
    skin = np.median(colors[cheek], axis=0)
    print('Cleaning duplicate photographed nostril shadows...', flush=True)
    cleaned, mask, _ = clean_nostril_shadows(texture, vertices, faces, uv, landmarks,
                                           weights['nose_ambient_accessibility'], skin)
    shutil.copytree(base, output)
    save_rgb(output / 'face_texture.png', cleaned)
    save_rgb(output / 'nostril_shadow_repair_mask.png', np.repeat(mask[..., None], 3, axis=2))
    colors = sample_texture(cleaned, uv)
    write_ply(output / 'face.ply', vertices, faces, colors)
    old_data = json.loads(re.search(r'const DATA=(.*);\n', (base / 'viewer.html').read_text()).group(1))
    models = [('face', vertices, faces, colors)]
    for name, filename in [('head', 'head_proxy.obj'), ('scalp', 'scalp.obj')]:
        v, f, _, _ = read_obj(base / filename)
        c = np.frombuffer(base64.b64decode(old_data[name]['c']), '<f4').reshape(-1, 3) * 255
        models.append((name, v, f, c))
    write_viewer(output / 'viewer.html', models, face_texture=cleaned, face_uv=uv)
    face = dict(vertices=vertices, faces=faces, uv=uv,
                image_landmarks=np.asarray(landmarks_json['image_landmarks_68']))
    head = dict(vertices=models[1][1], faces=models[1][2])
    create_previews(output, face, head, np.array(Image.open(base / 'source_frame.png')),
                    colors, models[1][3], face_texture=cleaned)
    board = Image.new('RGB', (880, 1880), 'white')
    draw = ImageDraw.Draw(board)
    for row, (name, yaw, pitch) in enumerate([('front', 0, 0), ('side', 55, -25),
                                             ('opposite_side', -55, -25), ('below', 0, -55)]):
        a, b = np.radians([pitch, yaw])
        rx = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
        ry = np.array([[np.cos(b), 0, np.sin(b)], [0, 1, 0], [-np.sin(b), 0, np.cos(b)]])
        rotation = rx @ ry
        for col, current in enumerate([texture, cleaned]):
            image = render_mesh(vertices @ rotation.T, faces, sample_texture(current, uv),
                      uv=uv, texture=current, size=440, bounds=(landmarks[30] @ rotation.T, .065))
            board.paste(Image.fromarray(image), (440 * col, 470 * row + 30))
            draw.text((440 * col + 10, 470 * row + 10), f'{name} / {"BEFORE" if col == 0 else "AFTER"}', fill='black')
            if col == 1:
                save_rgb(output / 'previews' / f'nose_{name}.png', image)
        if name in ('side', 'opposite_side'):
            board.crop((0, 470 * row, 880, 470 * (row + 1))).save(output / f'nose_{name}_comparison.png')
    board.save(output / 'nose_comparison.png')
    # Previous comparison images describe earlier iterations; discard from the derived output.
    for filename in ['nose_below_comparison.png', 'previews/nose_below_before.png']:
        (output / filename).unlink(missing_ok=True)
    (output / '结果说明.md').write_text('''# 重复鼻孔纹理修正版

使用 face.obj + face.mtl + face_texture.png，或浏览器打开 viewer.html。

问题：模型本来有一对鼻孔凹陷，照片的鼻孔阴影又被投到下方鼻翼皮肤上，侧面形成两层黑色开口。
处理：仅在鼻翼下缘的外侧皮肤区域，清除错位的照片阴影并从周边皮肤平滑插值补色；保留几何鼻孔及其原纹理。没有改动人脸几何。

nose_side_comparison.png 为同一侧面视角对比；nose_comparison.png 包含正面、侧面、仰视。修改也已写入OBJ纹理和PLY颜色。

这是局部纹理修饰，修饰区皮肤细节会变平滑；不能视为重建了真实鼻底。鼻形仍是单图3DMM估计，鼻孔内部阴影仍含几何先验。眼距63mm为假定展示尺度，头部和头皮为模板参考，尚未完成真实MonoHair发丝集成。所有处理在本机完成。
''')
    manifest = json.loads((base / 'manifest.json').read_text())
    manifest['appearance_fusion']['duplicate_nostril_shadow_cleanup'] = dict(
        status='local_texture_retouch', base=str(base), geometry_changed=False,
        mask_pixels=int(np.count_nonzero(mask)),
        note='Harmonic skin interpolation on misplaced photo shadows below geometric nostrils; local skin detail becomes smoother.')
    manifest['files'] = {str(p.relative_to(output)): dict(bytes=p.stat().st_size,
                              sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                        for p in sorted(output.rglob('*')) if p.is_file() and p.name != 'manifest.json'}
    (output / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f'Done: {output}; retouched mask pixels={np.count_nonzero(mask)}', flush=True)


if __name__ == '__main__':
    main()
