"""Supplement a fixed face geometry with same-person photos of its sides.

Correspondences use shared BFM topology; this is appearance fusion, not
multi-view geometry reconstruction. Large profile angles remain unreliable.
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path
import numpy as np
import cv2
from scipy.io import loadmat
from geometry import vertex_normals, sample_texture, write_obj, write_ply, read_obj
from reconstruction import FaceReconstructor
from input_media import load_source, yaw_degrees
from head_completion import complete_head
from rendering import save_rgb, render_mesh
from surface_visibility import observed_vertices, ambient_accessibility
from nose_texture_cleanup import clean_nostril_shadows
from viewer import write_viewer
from run import bake_atlas, create_previews, head_vertex_colors

ROOT = Path(__file__).resolve().parent


def blend_view_colors(colors, facing, primary_bias, fallback, primary_preserve_mask=None):
    colors, facing = np.asarray(colors, float), np.asarray(facing, float)
    if colors.ndim != 3 or colors.shape[:2] != facing.shape or colors.shape[2] != 3:
        raise ValueError('Expected VxNx3 colors and VxN facing values.')
    weights = np.clip((facing - .25) / .75, 0, 1) ** 4
    weights[0] *= 1 + 5 * np.asarray(primary_bias)
    total = weights.sum(0)
    weights /= np.maximum(total[None, :], 1e-12)
    if primary_preserve_mask is not None:
        preserve = np.asarray(primary_preserve_mask, float)
        if preserve.shape != (colors.shape[1],) or not np.isfinite(preserve).all():
            raise ValueError('primary_preserve_mask must contain one finite value per vertex.')
        preserve = np.clip(preserve, 0, 1)
        weights *= 1 - preserve[None, :]
        weights[0] += preserve
    fused = (colors * weights[..., None]).sum(0)
    fused[weights.sum(0) < 1e-12] = fallback
    return fused, weights


def project_primary_details(atlas, uv, faces, source_uv, source_rgb, preserve):
    """Project actual photo pixels, rather than interpolating vertex colors."""
    original = np.asarray(atlas)
    output = original.copy()
    height, width = output.shape[:2]
    xy = np.column_stack([uv[:, 0] * (width - 1), (1 - uv[:, 1]) * (height - 1)])
    for face in faces:
        if np.max(preserve[face]) <= 0:
            continue
        triangle = xy[face]
        low = np.maximum(np.floor(triangle.min(0)).astype(int), 0)
        high = np.minimum(np.ceil(triangle.max(0)).astype(int), [width - 1, height - 1])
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
        inside = (u >= -1e-6) & (v >= -1e-6) & (w >= -1e-6)
        mapped_uv = (u[..., None] * source_uv[face[0]] + v[..., None] * source_uv[face[1]]
                     + w[..., None] * source_uv[face[2]])
        photo = sample_texture(source_rgb, mapped_uv.reshape(-1, 2)).reshape(*u.shape, 3)
        opacity = np.clip(u * preserve[face[0]] + v * preserve[face[1]] + w * preserve[face[2]], 0, 1)
        patch = output[low[1]:high[1] + 1, low[0]:high[0] + 1]
        base = original[low[1]:high[1] + 1, low[0]:high[0] + 1]
        mixed = photo * opacity[..., None] + base * (1 - opacity[..., None])
        patch[inside] = np.clip(np.rint(mixed[inside]), 0, 255).astype(np.uint8)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', required=True, help='Completed primary reconstruction directory')
    parser.add_argument('--photos', nargs='+', required=True, help='Primary photo first, then same-person side photos')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    source, output = Path(args.base).resolve(), Path(args.output).resolve()
    if output.exists():
        raise ValueError('Use a new output directory to preserve previous results.')
    base_manifest = json.loads((source / 'manifest.json').read_text())
    engine = FaceReconstructor(eye_distance_mm=base_manifest['coordinates']['eye_center_distance_mm'])
    candidates, all_colors, all_facing, all_visible = [], [], [], []
    face, primary_image = None, None
    for index, path in enumerate(args.photos):
        image, info, estimate = load_source(path, engine)
        if index == 0:
            old_vertices = read_obj(source / 'face.obj')[0]
            if not np.allclose(estimate['vertices'], old_vertices, atol=1e-7):
                raise ValueError('First photo does not match the base reconstruction.')
            face, primary_image = estimate, image
            points, marks = estimate['vertices'], estimate['landmarks']
            nose_ids = np.flatnonzero((np.abs(points[:, 0] - marks[30, 0]) < .025)
                         & (points[:, 1] < marks[30, 1] + .012)
                         & (points[:, 1] > marks[33, 1] - .008))
        if abs(yaw_degrees(estimate['parameter'])) > 75:
            raise ValueError('Use frontal and oblique photos within about 75 degrees, not full profiles.')
        raw_uv = np.column_stack([estimate['projected'][:, 0] / (image.shape[1] - 1),
                                  1 - estimate['projected'][:, 1] / (image.shape[0] - 1)])
        if index == 0:
            primary_uv = raw_uv.copy()
        camera_normals = vertex_normals(estimate['vertices'], estimate['faces'])
        camera_normals = camera_normals @ estimate['parameter'][:12].reshape(3, 4)[:, :3].T
        camera_normals /= np.maximum(np.linalg.norm(camera_normals, axis=1, keepdims=True), 1e-12)
        facing = camera_normals[:, 2]
        print(f'Checking nose self-occlusion in photo {index + 1}...', flush=True)
        visible = observed_vertices(estimate['vertices'], estimate['faces'],
                                    estimate['parameter'][:12].reshape(3, 4)[:, :3], nose_ids)
        visible &= np.all((raw_uv >= 0) & (raw_uv <= 1), axis=1)
        facing[~visible] = -1
        facing[np.any((raw_uv < 0) | (raw_uv > 1), axis=1)] = -1
        all_visible.append(visible)
        all_facing.append(facing)
        all_colors.append(sample_texture(cv2.cvtColor(image, cv2.COLOR_BGR2RGB), raw_uv))
        candidates.append(dict(path=str(Path(path).resolve()), estimated_yaw_degrees=yaw_degrees(estimate['parameter'])))
    vertices, faces = face['vertices'], face['faces']
    cheek = ((np.abs(vertices[:, 0]) > .025) & (np.abs(vertices[:, 0]) < .05)
             & (vertices[:, 1] < -.025) & (vertices[:, 1] > -.06))
    skin = np.median(all_colors[0][cheek], axis=0)
    central_bias = np.exp(-((vertices[:, 0] / .05) ** 4))
    # Small independently estimated nose shapes cannot support naive blending of
    # nostril details. Preserve the primary photo with a smooth boundary instead.
    x = vertices[:, 0] - face['landmarks'][30, 0]
    y = vertices[:, 1]
    low = face['landmarks'][33, 1] - .022
    high = face['landmarks'][27, 1] + .012
    def smoothstep(value):
        value = np.clip(value, 0, 1)
        return value * value * (3 - 2 * value)
    preserve = smoothstep((.034 - np.abs(x)) / .012)
    preserve *= smoothstep((y - low) / .010) * smoothstep((high - y) / .010)
    # A frontal photo cannot describe the surfaces hidden inside the nostrils.
    # Never let feature preservation override a failed visibility test.
    primary_trust = np.ones(len(vertices))
    primary_trust[nose_ids] = all_visible[0][nose_ids]
    preserve *= primary_trust
    fused, weights = blend_view_colors(all_colors, all_facing, central_bias, skin,
                                       primary_preserve_mask=preserve)
    print('Estimating ambient accessibility of the nose recesses...', flush=True)
    accessibility = np.ones(len(vertices))
    accessibility[nose_ids] = ambient_accessibility(vertices, faces, nose_ids, radius=.015, samples=96)
    local_mask = smoothstep((.025 - np.abs(x)) / .006)
    local_mask *= smoothstep((y - (face['landmarks'][33, 1] - .008)) / .004)
    local_mask *= smoothstep(((face['landmarks'][30, 1] + .012) - y) / .004)
    # This is a baked geometric shading prior for weakly observed cavities,
    # not recovered nostril anatomy or measured illumination.
    photo_evidence = np.max(smoothstep((np.asarray(all_facing) + .05) / .30)
                            * np.asarray(all_visible), axis=0)
    cavity_shade = 1 - .80 * local_mask * (1 - photo_evidence) * (1 - accessibility) ** 1.5
    fused *= cavity_shade[:, None]
    full_uv = loadmat(ROOT / 'assets/BFM_UV.mat')['UV']
    uv = full_uv[np.load(ROOT / 'assets/indices.npy')]
    if uv.shape != (len(vertices), 2) or not np.isfinite(uv).all():
        raise ValueError('BFM UV mapping is incompatible with the reconstructed topology.')
    shutil.copytree(source, output)
    print('Baking canonical texture atlas from front and oblique photos...', flush=True)
    atlas = bake_atlas(vertices, faces, uv, faces, fused, skin, size=1536)
    atlas = project_primary_details(atlas, uv, faces, primary_uv,
                                     cv2.cvtColor(primary_image, cv2.COLOR_BGR2RGB), preserve)
    atlas, repair_mask, _ = clean_nostril_shadows(atlas, vertices, faces, uv,
                                                face['landmarks'], accessibility, skin)
    save_rgb(output / 'nostril_shadow_repair_mask.png', np.repeat(repair_mask[..., None], 3, axis=2))
    fused = sample_texture(atlas, uv)
    save_rgb(output / 'face_texture.png', atlas)
    write_obj(output / 'face.obj', vertices, faces, uv, material='face')
    write_ply(output / 'face.ply', vertices, faces, fused)
    face['uv'] = uv
    head = complete_head(face)
    head_colors, _ = head_vertex_colors(head, face, cv2.cvtColor(primary_image, cv2.COLOR_BGR2RGB), fused)
    ids, inverse = np.unique(head['scalp_faces'], return_inverse=True)
    write_viewer(output / 'viewer.html', [('face', vertices, faces, fused),
        ('head', head['vertices'], head['faces'], head_colors),
        ('scalp', head['vertices'][ids], inverse.reshape(-1, 3), np.tile(skin, (len(ids), 1)))],
        face_texture=atlas, face_uv=uv)
    create_previews(output, face, head, cv2.cvtColor(primary_image, cv2.COLOR_BGR2RGB), fused, head_colors,
                    face_texture=atlas)
    angle = np.radians(-55)
    rotation = np.array([[1, 0, 0], [0, np.cos(angle), -np.sin(angle)],
                          [0, np.sin(angle), np.cos(angle)]])
    for clay in (False, True):
        image = render_mesh(vertices @ rotation.T, faces, fused, size=600, clay=clay,
                            uv=uv, texture=atlas, bounds=(face['landmarks'][30] @ rotation.T, .075))
        save_rgb(output / 'previews' / ('nose_below_clay.png' if clay else 'nose_below.png'), image)
    np.savez_compressed(output / 'texture_view_weights.npz', weights=weights, uv=uv,
                        photo_visible=all_visible, nose_indices=nose_ids,
                        nose_ambient_accessibility=accessibility, cavity_shade=cavity_shade,
                        photo_evidence=photo_evidence)
    base_manifest['appearance_fusion'] = dict(
        method='shared-BFM correspondence, nose ray visibility, visible primary photo details, geometric cavity shading prior',
        sources=candidates, geometry_changed=False, geometry_source=candidates[0]['path'],
        unobserved_vertex_fraction=float(np.mean(weights.sum(0) == 0)),
        mean_source_weight=weights.mean(1).tolist(),
        primary_nose_preservation=True,
        primary_preservation_requires_visibility=True,
        duplicate_nostril_shadow_cleanup=dict(status='local_texture_retouch',
                     edited_atlas_pixels=int(np.count_nonzero(repair_mask)),
                     note='Removes photo nostril shadows misplaced on lower external nasal skin; preserves geometric cavities.'),
        nose_cavity_shading=dict(status='inferred_geometric_prior', radius_m=.015, samples=96,
                                 primary_hidden_vertices=int(np.sum(~all_visible[0][nose_ids])),
                                 photo_unseen_vertices=int(np.sum(~np.any(all_visible, axis=0)[nose_ids]))),
        limitations='Approximate correspondence; no calibrated multi-view geometry, no lighting decomposition.')
    base_manifest['validation']['mirrored_texture_vertex_fraction'] = 0
    base_manifest['warnings'] = [warning for warning in base_manifest['warnings']
                                  if 'mirrored visible-side' not in warning]
    base_manifest['warnings'].append('This derived version uses multiple photos for texture only; face geometry remains fixed to the primary photo.')
    base_manifest['timing']['note'] = 'Inherited timing describes base reconstruction only; texture supplementation is an extra step.'
    base_manifest['files'] = {p.name: dict(bytes=p.stat().st_size, sha256=hashlib.sha256(p.read_bytes()).hexdigest())
                              for p in output.iterdir() if p.is_file() and p.name != 'manifest.json'}
    (output / 'manifest.json').write_text(json.dumps(base_manifest, indent=2, ensure_ascii=False))
    print(f'Done: {output}', flush=True)


if __name__ == '__main__':
    main()
