#!/usr/bin/env python3
"""Photo/video -> dense textured face, head proxy, scalp, previews and metadata."""
import argparse
import hashlib
import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
import cv2
import numpy as np

from reconstruction import FaceReconstructor, project_vertices
from geometry import read_obj, write_obj, write_ply, sample_texture, vertex_normals
from head_completion import complete_head
from input_media import load_source, yaw_degrees
from rendering import render_mesh, add_label, save_rgb
from viewer import write_viewer

ROOT = Path(__file__).resolve().parent


def material(output, name, texture):
    (output / f'{name}.mtl').write_text(
        f'newmtl {name}\nKa 1 1 1\nKd 1 1 1\nKs 0 0 0\nd 1\nillum 1\nmap_Kd {texture}\n')


def bake_atlas(vertices, faces, uv, face_uv, colors, background, size=1024):
    image = np.tile(np.asarray(background, np.uint8), (size, size, 1))
    coverage = np.zeros((size, size), np.uint8)
    xy = np.column_stack([uv[:, 0] * (size - 1), (1 - uv[:, 1]) * (size - 1)])
    for face, ft in zip(faces, face_uv):
        triangle = xy[ft]
        low = np.maximum(np.floor(triangle.min(0)).astype(int), 0)
        high = np.minimum(np.ceil(triangle.max(0)).astype(int), size - 1)
        if np.any(low > high):
            continue
        a, b, c = triangle
        det = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(det) < 1e-10:
            continue
        x, y = np.meshgrid(np.arange(low[0], high[0] + 1), np.arange(low[1], high[1] + 1))
        u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / det
        v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / det
        w = 1 - u - v
        mask = (u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6)
        rgb = u[..., None] * colors[face[0]] + v[..., None] * colors[face[1]] + w[..., None] * colors[face[2]]
        image[low[1]:high[1] + 1, low[0]:high[0] + 1][mask] = np.clip(rgb[mask], 0, 255)
        coverage[low[1]:high[1] + 1, low[0]:high[0] + 1][mask] = 255
    # A two-pixel gutter prevents seams when Blender filters the atlas.
    for _ in range(3):
        expanded = cv2.dilate(coverage, np.ones((3, 3), np.uint8))
        new = (expanded > 0) & (coverage == 0)
        filled = cv2.blur(image.astype(float) * (coverage[..., None] > 0), (3, 3))
        denom = cv2.blur((coverage > 0).astype(float), (3, 3))
        image[new] = np.clip(filled[new] / np.maximum(denom[new, None], 1e-10), 0, 255)
        coverage = expanded
    return image


def head_vertex_colors(head, face, image_rgb, face_colors):
    cheek = ((np.abs(face['vertices'][:, 0]) > .025) & (np.abs(face['vertices'][:, 0]) < .05)
             & (face['vertices'][:, 1] < -.025) & (face['vertices'][:, 1] > -.06))
    skin = np.median(face_colors[cheek], axis=0)
    # The coarse template is a geometry reference. Do not project a misregistered
    # face photo onto its eye sockets; the dense face owns the identity texture.
    return np.tile(skin, (len(head['vertices']), 1)), skin


def create_previews(output, face, head, image_rgb, face_colors, head_colors, face_texture=None):
    preview = output / 'previews'
    preview.mkdir(exist_ok=True)
    cells = []
    photo = np.full((420, 420, 3), 241, np.uint8)
    ratio = min(360 / image_rgb.shape[1], 350 / image_rgb.shape[0])
    small = cv2.resize(image_rgb, None, fx=ratio, fy=ratio)
    y, x = (420 - small.shape[0]) // 2, (420 - small.shape[1]) // 2
    photo[y:y + small.shape[0], x:x + small.shape[1]] = small
    cells.append(add_label(photo, 'INPUT / selected source frame'))
    for name, angle in [('left', -45), ('front', 0), ('right', 45)]:
        image = render_mesh(face['vertices'], face['faces'], face_colors, yaw=angle, size=420,
                            uv=face['uv'], texture=face_texture)
        save_rgb(preview / f'face_{name}.png', image)
        cells.append(add_label(image.copy(), f'FACE / {angle:+} deg'))
    overlay = image_rgb.copy()
    for point in face['image_landmarks']:
        cv2.circle(overlay, tuple(np.round(point[:2]).astype(int)), max(1, image_rgb.shape[0] // 400), (40, 230, 145), -1)
    photo = np.full((420, 420, 3), 241, np.uint8)
    small = cv2.resize(overlay, None, fx=ratio, fy=ratio)
    photo[y:y + small.shape[0], x:x + small.shape[1]] = small
    cells.append(add_label(photo, '68 LANDMARKS / model estimate'))
    clay = render_mesh(face['vertices'], face['faces'], size=420, clay=True)
    save_rgb(preview / 'face_clay.png', clay)
    cells.append(add_label(clay.copy(), 'FACE GEOMETRY / prior-based'))
    for name, angle in [('front', 0), ('side', 65)]:
        image = render_mesh(head['vertices'], head['faces'], yaw=angle, size=420, clay=True)
        save_rgb(preview / f'head_{name}.png', image)
        cells.append(add_label(image.copy(), f'HEAD / template prior / {angle} deg'))
    board = np.vstack([np.hstack(cells[:4]), np.hstack(cells[4:])])
    header = np.full((90, board.shape[1], 3), 255, np.uint8)
    cv2.putText(header, 'Face reconstruction | course MVP', (24, 34), cv2.FONT_HERSHEY_SIMPLEX, .9, (35, 45, 60), 2, cv2.LINE_AA)
    cv2.putText(header, 'Single-view 3DMM estimate + template head completion. Hair alignment pending.',
                (24, 66), cv2.FONT_HERSHEY_SIMPLEX, .6, (85, 100, 120), 1, cv2.LINE_AA)
    save_rgb(output / 'overview.png', np.vstack([header, board]))


def run(args):
    started = time.perf_counter()
    output = Path(args.output).expanduser().resolve()
    if output.exists() and any(output.iterdir()) and not args.overwrite:
        raise ValueError(f'Output directory is not empty: {output}. Use --overwrite or another directory.')
    print('Loading verified pretrained models (CPU)...', flush=True)
    engine = FaceReconstructor(eye_distance_mm=args.eye_distance_mm)
    image, source_info, face = load_source(args.input, engine, args.max_frames, args.face_index)
    inference_seconds = time.perf_counter() - started
    print(f'Reconstructed {len(face["vertices"]):,} vertices; completing template head...', flush=True)
    head = complete_head(face)
    output.mkdir(parents=True, exist_ok=True)
    image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    face_colors = sample_texture(image_rgb, face['uv'])
    head_colors, skin = head_vertex_colors(head, face, image_rgb, face_colors)
    save_rgb(output / 'source_frame.png', image_rgb)
    save_rgb(output / 'face_texture.png', image_rgb)
    material(output, 'face', 'face_texture.png')
    write_obj(output / 'face.obj', face['vertices'], face['faces'], face['uv'], material='face')
    write_ply(output / 'face.ply', face['vertices'], face['faces'], face_colors)
    write_obj(output / 'face_neutral.obj', face['neutral_vertices'], face['faces'])
    atlas = bake_atlas(head['vertices'], head['faces'], head['uv'], head['face_uv'], head_colors, skin)
    save_rgb(output / 'head_texture.png', atlas)
    material(output, 'head', 'head_texture.png')
    write_obj(output / 'head_proxy.obj', head['vertices'], head['faces'], head['uv'], head['face_uv'], material='head')
    write_ply(output / 'head_proxy.ply', head['vertices'], head['faces'], head_colors)
    # Compact scalp indexing prevents disconnected, unused face vertices in the scalp OBJ.
    scalp_ids, inverse = np.unique(head['scalp_faces'], return_inverse=True)
    scalp_faces = inverse.reshape(-1, 3)
    write_obj(output / 'scalp.obj', head['vertices'][scalp_ids], scalp_faces)
    np.savez_compressed(output / 'parameters.npz', parameter=face['parameter'],
                        identity=face['parameter'][12:52], expression=face['parameter'][52:62],
                        roi=face['roi'], bfm_units_to_meters=face['bfm_units_to_meters'],
                        bfm_origin=face['bfm_origin'], template_to_face=head['template_to_face'],
                        face_to_template=head['face_to_template'])
    landmark_names = {'eye_left_image': face['landmarks'][36:42].mean(0),
                      'eye_right_image': face['landmarks'][42:48].mean(0),
                      'nose_tip': face['landmarks'][30], 'chin': face['landmarks'][8],
                      'mouth_left_image': face['landmarks'][48], 'mouth_right_image': face['landmarks'][54]}
    (output / 'landmarks.json').write_text(json.dumps(dict(unit='meter', frame='face_local',
        naming='left/right refer to the input image, not the subject anatomy',
        anchors={k: v.tolist() for k, v in landmark_names.items()},
        landmarks_68=face['landmarks'].tolist(), image_landmarks_68=face['image_landmarks'].tolist()), indent=2))
    scalp_colors = np.tile(skin, (len(scalp_ids), 1))
    write_viewer(output / 'viewer.html', [('face', face['vertices'], face['faces'], face_colors),
                 ('head', head['vertices'], head['faces'], head_colors),
                 ('scalp', head['vertices'][scalp_ids], scalp_faces, scalp_colors)],
                 face_texture=image_rgb, face_uv=face['uv'])
    if not args.skip_preview:
        print('Rendering three views and acceptance overview (CPU)...', flush=True)
        create_previews(output, face, head, image_rgb, face_colors, head_colors, face_texture=image_rgb)
    yaw = yaw_degrees(face['parameter'])
    warnings = ['Absolute scale uses an assumed eye-center distance; it is not a measurement.',
                'Single-photo projection includes source lighting and occluders such as glasses.',
                'Back-facing texture vertices use a mirrored visible-side approximation when available.',
                'Head back, ears and scalp are completed from a template prior.',
                'head_proxy is an approximate completion, not a FLAME/SMPL-X fit or a validated collision body.']
    if abs(yaw) > 25:
        warnings.append('Large head yaw: far-side geometry and texture are weakly constrained; prefer a frontal photo.')
    if face['face_count'] > 1:
        warnings.append('Multiple faces detected; selected by area order. Use --face-index to choose another.')
    manifest = dict(schema_version=1, created_utc=datetime.now(timezone.utc).isoformat(),
        method='3DDFA_V2 official MobileNet 1.0 + BFM, CPU, two-pass face crop', source=source_info,
        geometry=dict(vertices=len(face['vertices']), faces=len(face['faces']), estimated_yaw_degrees=yaw),
        coordinates=dict(unit='meter', origin='midpoint of modeled eye centers', x='input-image right',
                         y='up', z='front of face', eye_center_distance_mm=args.eye_distance_mm,
                         scale_status='assumed' if args.eye_distance_mm == 63 else 'user_supplied_normalization'),
        head_completion=dict(status='template_prior', vertices=len(head['vertices']),
                             faces=len(head['faces']), scalp_faces=len(scalp_faces),
                             template_anchor_fit_rmse_m=head['anchor_rmse_m'],
                             rmse_interpretation='Internal approximate template registration residual, NOT reconstruction accuracy.'),
        hair_alignment=dict(status='not_aligned', face_to_template=head['face_to_template'].tolist(),
                            note='Template mapping is only an initialization; requires same-subject hair assets and landmark verification.'),
        validation=dict(finite_vertices=bool(np.isfinite(face['vertices']).all()),
                        clipped_uv_fraction=face['clipped_uv_fraction'],
                        mirrored_texture_vertex_fraction=float(face['texture_inferred'].mean()),
                        no_3d_ground_truth=True),
        timing=dict(load_and_inference_seconds=inference_seconds, total_seconds=time.perf_counter() - started),
        runtime=dict(python=platform.python_version(), platform=platform.platform(), device='cpu'),
        upstream_commit=json.loads((ROOT / 'assets_manifest.json').read_text())['commit'], warnings=warnings)
    for path in [output / 'face.obj', output / 'head_proxy.obj', output / 'scalp.obj']:
        read_obj(path)  # Confirm independently loadable mesh syntax before reporting success.
    manifest['files'] = {p.name: dict(bytes=p.stat().st_size,
        sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in output.iterdir() if p.is_file() and p.name != 'manifest.json'}
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(f'Done: {output}\nPreview: {output / "viewer.html"}\nTotal: {manifest["timing"]["total_seconds"]:.2f}s', flush=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, help='Photo or video path')
    parser.add_argument('--output', default=str(ROOT / 'outputs/my_face'))
    parser.add_argument('--eye-distance-mm', type=float, default=63.)
    parser.add_argument('--max-frames', type=int, default=24, help='Maximum sampled video frames')
    parser.add_argument('--face-index', type=int, default=0, help='0 = largest detected face')
    parser.add_argument('--skip-preview', action='store_true')
    parser.add_argument('--overwrite', action='store_true')
    args = parser.parse_args()
    try:
        run(args)
    except (ValueError, FileNotFoundError, RuntimeError, OSError) as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
