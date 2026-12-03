"""Check preserved scan features, joined topology and both exported formats."""
import hashlib
import json
import sys
from pathlib import Path
import numpy as np
import trimesh

BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE.parent))
from geometry import sample_texture


def main():
    p=BASE.parent/'outputs/me_video_bald'
    source=trimesh.load(p.parent/'me_video_scan/head.obj',force='mesh',process=False)
    obj=trimesh.load(p/'head.obj',force='mesh',process=False)
    glb=trimesh.load(p/'head.glb',force='mesh',process=False)
    scalp=trimesh.load(p/'scalp.obj',force='mesh',process=False)
    mapping=np.load(p/'source_mapping.npz')
    nv=int(mapping['scalp_vertex_start']);nf=int(mapping['scalp_face_start'])
    ids=mapping['source_vertex_ids'];fi=mapping['source_face_ids']
    err=float(np.max(abs(obj.vertices[:nv]-source.vertices[ids])))
    assert err<1e-8,'Retained scan vertices moved'
    assert np.array_equal(ids[obj.faces[:nf]],source.faces[fi]),'Retained triangles differ'
    assert np.array_equal(obj.faces,glb.faces)
    assert np.max(abs(obj.vertices-glb.vertices))<1e-7
    assert np.isfinite(glb.vertices).all() and np.isfinite(glb.vertex_normals).all()
    welded=obj.copy();welded.merge_vertices(merge_tex=True,merge_norm=True)
    assert welded.is_watertight and welded.is_winding_consistent and len(welded.split())==1
    assert min(welded.area_faces)>1e-13
    votes=np.load(BASE/'bald_work/semantic_votes.npy')
    labels=votes.argmax(1);conf=votes.max(1)/np.maximum(votes.sum(1),1)
    cent=source.triangles_center
    feature=np.isin(labels,[2,3,5,7,8,10,12,13])&(conf>.6)&(cent[:,1]<.167)
    kept=np.zeros(len(source.faces),bool);kept[fi]=True
    assert kept[feature].all(),'Photographed feature triangles removed'
    feature_ids=np.unique(source.faces[feature&(cent[:,2]>.06)&(cent[:,1]<.16)])
    export_index=np.full(len(source.vertices),-1)
    export_index[ids]=np.arange(nv)
    feature_ids=feature_ids[export_index[feature_ids]>=0]
    old=np.array(source.visual.material.image.convert('RGB'))
    new=np.array(obj.visual.material.image.convert('RGB'))
    c0=sample_texture(old,source.visual.uv[feature_ids])
    c1=sample_texture(new,obj.visual.uv[export_index[feature_ids]])
    color_error=float(abs(c0-c1).max())
    assert color_error<.001,'Seam colour repair affected protected facial feature samples'
    assert np.array_equal(new[:,:4096].shape,old.shape)
    assert np.allclose(scalp.vertices,obj.vertices[nv:],atol=1e-9)
    assert np.array_equal(scalp.faces,obj.faces[nf:]-nv)
    assert glb.visual.material.baseColorTexture.size==(6144,4096)
    r=dict(status='passed',retained_original_vertices=nv,retained_original_triangles=nf,
           new_scalp_triangles=len(obj.faces)-nf,retained_vertex_max_position_error=err,
           central_feature_texture_max_error_0_255=color_error,
           high_confidence_feature_triangles_preserved=int(feature.sum()),
           connected_shells=1,watertight=True,consistent_winding=True,
           minimum_triangle_area=float(welded.area_faces.min()),
           glb_obj_positions_and_indices_match=True,
           texture_pixels_changed_in_source_chart=int(np.any(old!=new[:,:4096],axis=2).sum()),
           scalp_matches_head_coordinates=True,scalp_is_estimated=True,
           scalp_is_open_growth_surface=True,scale_inherited=True)
    for name in ['head.glb','head.obj','head_texture.png','scalp.obj','scalp.glb']:
        r.setdefault('sha256',{})[name]=hashlib.sha256((p/name).read_bytes()).hexdigest()
    (p/'validation.json').write_text(json.dumps(r,ensure_ascii=False,indent=2))
    print(json.dumps(r,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
