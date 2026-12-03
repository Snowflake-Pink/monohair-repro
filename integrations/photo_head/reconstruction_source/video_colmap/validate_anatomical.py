"""Export, identity-preservation, seam and growth-domain checks on saved files.

Numeric checks do not constitute a claim of realistic anatomy or team integration.
"""
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import trimesh

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE.parent))
from geometry import sample_texture


def seam_angles(vertices, faces, source_face_count):
    mesh = trimesh.Trimesh(vertices, faces, process=False)
    adjacent = mesh.face_adjacency
    seam = ((adjacent[:, 0]<source_face_count)!=(adjacent[:, 1]<source_face_count))
    pairs = adjacent[seam]
    normals = mesh.face_normals
    angles = np.degrees(np.arccos(np.clip((normals[pairs[:, 0]]*normals[pairs[:, 1]]).sum(1), -1, 1)))
    centers = mesh.triangles_center[pairs].mean(1)
    def stats(mask):
        a = angles[mask]
        return dict(edges=int(mask.sum()), median_deg=float(np.median(a)),
                    p95_deg=float(np.quantile(a, .95)), max_deg=float(a.max()))
    return dict(all=stats(np.ones(len(angles), bool)),
                forehead=stats((centers[:, 2]>.07)&(centers[:, 1]>.14)),
                rear=stats(centers[:, 2]<0))


def main():
    out = BASE.parent/'outputs/me_anatomical_head'
    source = trimesh.load(out.parent/'me_video_scan/head.obj', process=False)
    old = trimesh.load(out.parent/'me_video_bald/head.obj', process=False)
    old_mapping = np.load(out.parent/'me_video_bald/source_mapping.npz')
    obj = trimesh.load(out/'head.obj', process=False)
    glb = trimesh.load(out/'head.glb', force='mesh', process=False)
    scalp = trimesh.load(out/'scalp.obj', process=False)
    scalp_glb = trimesh.load(out/'scalp.glb', force='mesh', process=False)
    data = np.load(out/'source_mapping.npz')
    nv, nf = int(data['scalp_vertex_start']), int(data['scalp_face_start'])
    ids, fi = data['source_vertex_ids'], data['source_face_ids']
    fixed = data['fixed_source_vertices']
    delta = np.linalg.norm(obj.vertices[:nv]-source.vertices[ids], axis=1)
    assert delta[fixed].max()<1e-8, 'Protected scan geometry changed'
    assert np.array_equal(ids[obj.faces[:nf]], source.faces[fi]), 'Original face triangles changed'
    assert np.isfinite(obj.vertices).all() and np.isfinite(glb.vertex_normals).all()
    assert np.array_equal(obj.faces, glb.faces)
    assert abs(obj.vertices-glb.vertices).max()<1e-7
    p = data['physical_vertices']; f = data['physical_faces']
    welded = trimesh.Trimesh(p, f, process=False)
    assert welded.is_watertight and welded.is_winding_consistent
    assert len(welded.split(only_watertight=False))==1
    assert welded.area_faces.min()>1e-13
    assert welded.volume>0
    assert abs(scalp.vertices-obj.vertices[data['growth_head_vertex_ids']]).max()<1e-8
    assert np.array_equal(data['growth_head_vertex_ids'][scalp.faces],
                          obj.faces[data['growth_head_face_ids']])
    assert np.array_equal(scalp.faces, scalp_glb.faces)
    assert abs(scalp.vertices-scalp_glb.vertices).max()<1e-7
    scalp_welded = scalp.copy()
    scalp_welded.merge_vertices(merge_tex=True, merge_norm=True)
    assert len(scalp_welded.split(only_watertight=False))==1, 'Disconnected growth region'
    assert scalp_welded.is_winding_consistent
    # Exact photometric retention on central identity features, independent of
    # changes to eyebrow/forehead geometry in the broad transition band.
    central = fixed&(source.vertices[ids, 2]>.065)&(source.vertices[ids, 1]<.132)
    old_texture = np.asarray(source.visual.material.image.convert('RGB'))
    new_texture = np.asarray(obj.visual.material.image.convert('RGB'))
    c0 = sample_texture(old_texture, source.visual.uv[ids[central]])
    c1 = sample_texture(new_texture, obj.visual.uv[:nv][central])
    texture_error = float(abs(c0-c1).max())
    assert texture_error<.001, 'Central identity texture changed'
    inv = data['vertex_to_physical']
    _, first = np.unique(np.round(old.vertices, 9), axis=0, return_index=True)
    _, old_inverse = np.unique(np.round(old.vertices, 9), axis=0, return_inverse=True)
    before = seam_angles(old.vertices[first], old_inverse[old.faces], int(old_mapping['scalp_face_start']))
    after = seam_angles(p, f, nf)
    # This is the actual seam discontinuity, not a generic manifold check.
    assert after['forehead']['p95_deg']<before['forehead']['p95_deg'], 'Forehead seam did not improve'
    fit = np.load(BASE/'anatomical_work/template_fit.npz')
    matrix = fit['matrix']
    local = (scalp.vertices-matrix[:3, 3])@np.linalg.inv(matrix[:3, :3]).T
    face_centers = local[scalp.faces].mean(1)
    anterior = face_centers[:, 2]>.04
    assert anterior.any() and face_centers[anterior, 1].min()>1.579, 'Growth surface extends onto forehead'
    report = dict(status='passed', vertices=len(obj.vertices), triangles=len(obj.faces),
                  watertight=True, consistent_winding=True, connected_components=1,
                  minimum_triangle_area_m2=float(welded.area_faces.min()),
                  protected_scan_vertices=int(fixed.sum()), protected_max_position_error_m=float(delta[fixed].max()),
                  central_feature_texture_max_error_0_255=texture_error,
                  transition_position_change_p95_m=float(np.quantile(delta[~fixed], .95)),
                  transition_position_change_max_m=float(delta.max()),
                  scalp_coordinates_and_indices_match=True, glb_obj_match=True,
                  growth_surface_components=1, growth_surface_winding_consistent=True,
                  seam_angles_before=before, seam_angles_after=after,
                  head_estimation='template prior in unobserved areas; not a measured bald skull',
                  real_team_hair_integration_verified=False,
                  self_intersections='not exhaustively tested; multiview visual inspection required')
    for name in ['head.glb', 'head.obj', 'scalp.glb', 'scalp.obj', 'head_texture.png']:
        report.setdefault('sha256', {})[name] = hashlib.sha256((out/name).read_bytes()).hexdigest()
    (out/'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
